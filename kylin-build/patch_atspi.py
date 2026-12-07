#!/usr/bin/env python3
from pathlib import Path
import re

p = Path('crates/linux/src/tree/properties/interface_reads.rs')
s = p.read_text()
start = s.index('async fn action_name(')
end = s.index('#[cfg(test)]', start)
original = s[start:end]
if original.count('"GetActions"') != 1 or 'pub(in crate::tree) async fn read_actions(' not in original:
    raise SystemExit('Unexpected upstream source; review before patching')
replacement = r'''async fn action_name(
    connection: &Connection,
    element: &AtspiElement,
    index: i32,
    liveness: Liveness,
) -> Result<Field<String>, AdapterError> {
    let reply = call(connection, element, ACTION_INTERFACE, "GetName", &(index,)).await;
    field(deserialize::<String>(reply), liveness)
}

// Legacy ATK bridges can abort the target on the bulk action query.
// Never issue that query, even as a fallback. Preserve native indices.
pub(in crate::tree) async fn read_actions(
    connection: &Connection,
    element: &AtspiElement,
    interfaces: &Field<Vec<String>>,
    liveness: Liveness,
) -> Result<Field<Vec<String>>, AdapterError> {
    if let Some(skipped) = skipped_without(interfaces, ACTION_INTERFACE) {
        return Ok(skipped);
    }
    let reply = call(
        connection,
        element,
        crate::system::PROPERTIES_INTERFACE,
        "Get",
        &(ACTION_INTERFACE, "NActions"),
    )
    .await;
    let count = match field(
        deserialize::<zbus::zvariant::OwnedValue>(reply),
        liveness,
    )? {
        Field::Present(value) => match value.downcast_ref::<i32>() {
            Ok(n) if (0..=1024).contains(&n) => n,
            Ok(n) => return Ok(Field::Failed(format!("Invalid action count: {n}"))),
            Err(e) => return Ok(Field::Failed(e.to_string())),
        },
        Field::Absent => return Ok(Field::Failed("Action count absent".to_owned())),
        Field::Failed(detail) => return Ok(Field::Failed(detail)),
    };
    let names = collect_bounded(
        ACTION_NAMES_IN_FLIGHT,
        (0..count).map(|i| action_name(connection, element, i, liveness)),
    )
    .await;
    finish_action_names(names)
}

fn finish_action_names(
    reads: Vec<Result<Field<String>, AdapterError>>,
) -> Result<Field<Vec<String>>, AdapterError> {
    // Propagate transport/object loss before returning any field failure.
    let fields = reads.into_iter().collect::<Result<Vec<_>, _>>()?;
    let mut names = Vec::with_capacity(fields.len());
    for (index, read) in fields.into_iter().enumerate() {
        match read {
            Field::Present(name) => names.push(name),
            Field::Absent => return Ok(Field::Failed(format!("Action {index} absent"))),
            Field::Failed(detail) => return Ok(Field::Failed(detail)),
        }
    }
    Ok(Field::Present(names))
}
'''
p.write_text(s[:start] + replacement + s[end:])

t = p.with_name('interface_reads_tests.rs')
ts = t.read_text()
old = '"click".to_owned(),'
if ts.count(old) != 1:
    raise SystemExit('Unexpected action_name test; review before patching')
ts = ts.replace(old, 'super::Liveness::Alive,')
ts = ts.replace('action_name_transport_loss_cannot_use_the_listed_fallback', 'action_name_transport_loss_ends_observation')
ts += r'''

#[test]
fn legacy_action_names_preserve_native_indices() {
    let reads = vec![
        Ok(Field::Present("click".to_owned())),
        Ok(Field::Present(String::new())),
        Ok(Field::Present("open".to_owned())),
    ];
    assert_eq!(super::finish_action_names(reads).expect("read"), listed(&["click", "", "open"]));
}

#[test]
fn legacy_action_names_do_not_hide_failed_reads() {
    let reads = vec![Ok(Field::Present("click".to_owned())), Ok(Field::Failed("unreadable".to_owned()))];
    assert!(super::finish_action_names(reads).expect("read").is_failed());
}
'''
t.write_text(ts)

# These two helpers are reachable only through cfg(test) modules.
# Verify the module wiring before allowing their bulk calls.
live = Path('crates/linux/src/actions/live')
modules = (live / 'mod.rs').read_text()
for module in ('live_bench', 'live_write_tests'):
    if not re.search(r'#\[cfg\(test\)\]\s+pub\(super\) mod ' + module + r';', modules):
        raise SystemExit(f'Expected test-only module: {module}')
if not re.search(r'#\[path = "live_write_rig\.rs"\]\s+mod rig;',
                 (live / 'live_write_tests.rs').read_text()):
    raise SystemExit('Unexpected live_write_rig module wiring')
test_only = {live / 'live_bench.rs', live / 'live_write_rig.rs'}

# Refuse to build if another literal bulk call remains in production Linux Rust.
hits = []
for f in Path('crates/linux/src').rglob('*.rs'):
    if f in test_only:
        print(f'Test-only file excluded from production scan: {f}')
        continue
    if f.name.endswith('_tests.rs') or 'tests' in f.parts or 'test_support' in f.parts:
        continue
    for i, line in enumerate(f.read_text().splitlines(), 1):
        if re.search(r'"GetActions"', line) and not line.lstrip().startswith('//'):
            hits.append(f'{f}:{i}: {line}')
if hits:
    raise SystemExit('Remaining bulk calls (review required):\n' + '\n'.join(hits))
print('Legacy AT-SPI patch applied')
