"""Makes ham891/field/mesh_table.py from Meshtastic's own definitions (github.com/meshtastic/protobufs, GPL-3.0). Only needed to follow a new firmware.
python3 packaging/mesh_table.py FOLDER_WITH_meshtastic/*_pb2.py VERSION FOLDER_WITH_*.options     (make those with protoc --python_out)"""
import json
import pathlib
import re
import sys
sys.path.insert(0, sys.argv[1])
from meshtastic import admin_pb2, apponly_pb2, config_pb2, field_metadata_pb2, mesh_pb2, module_config_pb2, portnums_pb2, telemetry_pb2  # noqa: E402

SKIP = {"XModem", "MqttClientProxyMessage", "DeviceUIConfig", "LoRaRegionPresetMap", "LockdownStatus", "LockdownAuth", "DisplayFrame", "DisplayPalette", "FileInfo", "LogRecord", "SensorConfig", "KeyVerificationAdmin",
        "NodeRemoteHardwarePinsResponse", "OTAEvent", "InputEvent", "DeviceConnectionStatus", "SessionkeyConfig", "ChannelSet_"}
KINDS = {1: "double", 2: "float", 3: "int", 4: "uint", 5: "int", 7: "fixed", 8: "bool", 9: "text", 12: "bytes", 13: "uint", 14: "enum", 15: "sfixed", 17: "sint", 18: "sint"}
LABELS = {"buzzer_mode": "Buzzer", "fem_lna_mode": "Receive amplifier", "ipv6_enabled": "IPv6", "packet_signature_policy": "Signed messages", "node_status": "Status text", "clear_on_reboot": "Clear when it restarts"}
FLAGS = {"position_flags": config_pb2.Config.PositionConfig.PositionFlags, "enabled_protocols": config_pb2.Config.NetworkConfig.ProtocolFlags}
NAMES = {"lora": "LoRa radio", "device": "Device", "mqtt": "MQTT", "tak": "TAK", "paxcounter": "People counter", "statusmessage": "Status message", "store_forward": "Store and forward"}
messages, enums = {}, {}
# The device holds text in fixed spaces and drops a whole message that doesn't fit, so the limits matter. From the .options files beside the definitions.
LIMITS = {(m[1], m[2]): int(m[3]) for f in pathlib.Path(sys.argv[3]).glob("*.options") for m in re.finditer(r"^\*(\w+\.\w+)\s+(\w+):\s*(\d+)", f.read_text(), re.M)}


def note(o, kind):
    return o.GetOptions().Extensions[getattr(field_metadata_pb2, kind)]


def nice(s):
    return s.replace("_", " ").capitalize() if s.isupper() or "_" in s else s


def walk(d):
    if d.name in messages:
        return
    out = messages[d.name] = {}
    for f in d.fields:
        if f.type == 11:
            if f.message_type.name in SKIP:
                continue
            walk(f.message_type)
        out[f.number] = [f.name, "m:" + f.message_type.name if f.type == 11 else KINDS[f.type]] + ([1] if f.is_repeated else [])


def choices(e):
    return [[v.number, note(v, "enum_value_metadata").label or nice(v.name)] for v in e.values if not v.GetOptions().deprecated]


def sections():
    for top, kind, base in ((config_pb2.Config, "config", 5000), (module_config_pb2.ModuleConfig, "module", 7000)):
        for s in top.DESCRIPTOR.fields:
            if s.name in ("sessionkey", "device_ui"):
                continue
            rows = []
            for f in s.message_type.fields:
                o, label = note(f, "field_metadata"), LABELS.get(f.name)
                if f.type == 11 or f.GetOptions().deprecated or not (o.label or label):
                    continue
                r = {"n": base + s.number * 100 + (f.number if f.number < 100 else f.number - 10), "key": f.name, "kind": KINDS[f.type], "label": o.label or label}
                for k, v in (("more", o.description), ("words", o.keywords.replace("|", " ")), ("unit", o.unit), ("since", o.since_firmware)):
                    if v: r[k] = v
                for k, v in (("lo", "min_value"), ("hi", "max_value")):
                    if o.HasField(v): r[k] = getattr(o, v)
                for k, v in (("secret", o.sensitive), ("expert", o.admin_only or o.diy_only), ("many", f.is_repeated)):
                    if v: r[k] = 1
                name = f"{s.message_type.name}.{f.name}"
                if f.type == 9: r["max"] = LIMITS[name, "max_size"] - 1
                if f.is_repeated: r["many"] = LIMITS[name, "max_count"]
                if f.type == 13: r.setdefault("hi", 2 ** LIMITS.get((name, "int_size"), 32) - 1); r.setdefault("lo", 0)
                if f.type == 14: r["options"] = choices(f.enum_type)
                if f.name in FLAGS: r["flags"] = [c for c in choices(FLAGS[f.name].DESCRIPTOR) if c[0]]
                rows.append(r)
            if rows:
                yield {"kind": kind, "key": s.name, "name": NAMES.get(s.name) or s.name.replace("_", " ").capitalize(), "rows": rows}


for m in (mesh_pb2.ToRadio, mesh_pb2.FromRadio, mesh_pb2.Data, mesh_pb2.User, mesh_pb2.Position, mesh_pb2.Routing, mesh_pb2.Waypoint, mesh_pb2.RouteDiscovery, telemetry_pb2.Telemetry, admin_pb2.AdminMessage, apponly_pb2.ChannelSet):
    walk(m.DESCRIPTOR)
for name, e in (("port", portnums_pb2.PortNum), ("error", mesh_pb2.Routing.Error), ("role", config_pb2.Config.DeviceConfig.Role), ("note", mesh_pb2.ClientNotification.NotificationType)):
    enums[name] = {v.number: note(v, "enum_value_metadata").label or nice(v.name) for v in e.DESCRIPTOR.values}
enums["hardware"] = {v.number: v.name.replace("_", " ").title() for v in mesh_pb2.HardwareModel.DESCRIPTOR.values}
S = list(sections()); ns = [r["n"] for s in S for r in s["rows"]]; assert len(ns) == len(set(ns))
d = lambda x: json.dumps(x, separators=(",", ":"), ensure_ascii=False)
out = [f'"""Made by packaging/mesh_table.py from Meshtastic\'s definitions {sys.argv[2]} (GPL-3.0). Don\'t edit by hand."""', "import json", "MESSAGES = {"]
out += [f"    {k!r}: {v!r}," for k, v in messages.items()] + ["}", "ENUMS = {"] + [f"    {k!r}: {v!r}," for k, v in enums.items()] + ["}", "SECTIONS = ["]
out += [f"    {s!r}," for s in S] + ["]"]
out.remove("import json")
pathlib.Path(__file__).parents[1].joinpath("ham891/field/mesh_table.py").write_text("\n".join(out) + "\n", encoding="utf-8")
print(len(messages), "messages,", len(ns), "settings in", len(S), "sections")
