#!/usr/bin/env python3
"""Add explicit OVS rendering to the pinned OAI core NAD templates."""

from __future__ import annotations

from pathlib import Path
import sys

OVS_MARKER = '{{- if eq .type "ovs" }}'
TAIL = """---
{{- end }}
{{- end }}
{{- end }}
{{- end }}
"""

OVS_BLOCK = """---
{{- end }}

{{- if eq .type "ovs" }}
apiVersion: "k8s.cni.cncf.io/v1"
kind: NetworkAttachmentDefinition
metadata:
  name: {{ $.Release.Name }}-{{ .name }}
  labels:
    app: {{ $.Release.Name }}
spec:
  config: '{
    "cniVersion": "0.3.1",
    "name": "{{ $.Release.Name }}-{{ .name }}",
    "type": "ovs",
    "bridge": "{{ .hostInterface }}",
    "ipam": {
      "type": "static",
      "addresses": [
        { "address": "{{ .ipAdd }}/{{ .netmask }}" }
      ]
      {{- if .routes }},
      "routes": {{ toJson .routes }}
      {{- end }}
      {{- if .gateway }},
      "gateway": "{{ .gateway }}"
      {{- end }}
    }
  }'
---
{{- end }}
{{- end }}
{{- end }}
{{- end }}
"""


def adapt(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    if OVS_MARKER in text:
        return False
    if text.count(TAIL) != 1:
        raise SystemExit(
            f"{path}: unexpected pinned OAI NAD template shape; "
            f"expected one terminal insertion point, found {text.count(TAIL)}"
        )
    path.write_text(text.replace(TAIL, OVS_BLOCK, 1), encoding="utf-8")
    return True


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        raise SystemExit("usage: patch_oai_core_ovs_nad.py NAD_TEMPLATE [...]")
    changed = False
    for argument in argv[1:]:
        path = Path(argument)
        if not path.is_file():
            raise SystemExit(f"missing OAI core NAD template: {path}")
        changed = adapt(path) or changed
    print("changed" if changed else "unchanged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
