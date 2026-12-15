"""Inspect figure payloads from both native and persistent chart renderers."""
import json
from types import SimpleNamespace


def charts(app):
    found = list(app.get("plotly_chart"))
    for node in app.get("component_instance"):
        if node.proto.component_name.endswith(".persistent_plot"):
            args = json.loads(node.proto.json_args)
            spec = args["spec"]
            found.append(SimpleNamespace(proto=SimpleNamespace(
                id=node.proto.id, spec=spec if isinstance(spec, str) else json.dumps(spec))))
    return found
