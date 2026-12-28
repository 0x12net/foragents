"""Extract symbol links and connectivity from the native XML export."""


def parse(root):
    parts = {}
    paths = {s.get("tstamps"): s.findtext("title_block/source", "") for s in root.findall("design/sheet")}
    for c in root.findall("components/comp"):
        props = {p.get("name"): p.get("value") for p in c.findall("property")}
        if "exclude_from_board" in props:
            continue
        ref = c.attrib["ref"]
        if ref in parts or "?" in ref:
            raise ValueError(f"Annotate schematic first: {ref}")
        sheet = c.find("sheetpath")
        path = sheet.attrib["tstamps"]
        parts[ref] = {
            "value": c.findtext("value", ""),
            "fields": {
                f.attrib["name"]: f.text or ""
                for f in c.findall("fields/field")
                if f.get("name") not in ("Reference", "Value", "Footprint")
            },
            "footprint": c.findtext("footprint", ""),
            "datasheet": c.findtext("datasheet") or c.findtext("fields/field[@name='Datasheet']", ""),
            "path": path.rstrip("/") + "/" + c.findtext("tstamps").split()[0],
            "sheet": sheet.attrib["names"],
            "file": paths.get(path, props.get("Sheetfile", "")),
            "dnp": "dnp" in props,
            "exclude_bom": "exclude_from_bom" in props,
        }
    if not parts:
        raise ValueError("No board components")
    nets = {}
    for net in root.findall("nets/net"):
        pins = [(n.attrib["ref"], n.attrib["pin"]) for n in net.findall("node") if n.attrib["ref"] in parts]
        for node in net.findall("node"):
            ref = node.get("ref")
            if ref in parts:
                parts[ref].setdefault("pins", []).append(
                    {
                        "number": node.get("pin"),
                        "function": node.get("pinfunction"),
                        "type": node.get("pintype"),
                        "net": net.get("name"),
                    }
                )
        if pins:
            nets[net.attrib["name"]] = pins
    return parts, nets


def native_net(name):
    """KiCad XML exposes literal pin-name slashes in generated net labels."""
    if name.startswith(("Net-(", "unconnected-(")):
        return name.replace("/", "{slash}")
    return name
