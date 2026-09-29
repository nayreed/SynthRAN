# Ambient-IoT examples

These examples exercise SynthRAN's native Ambient-IoT model through reusable,
scenario-driven runs. Generate observations and an immutable workload locally
with `python -m synthran.cli model run`; live delivery additionally requires an
explicit Cellular Ambient-IoT Reader composition and an accepted testbed.

```sh
python -m synthran.cli model run --config synthran/ambient_iot/examples/broadcast.yml --output results/broadcast/model
python -m synthran.cli model run --config synthran/ambient_iot/examples/broadcast_sic.yml --output results/broadcast-sic/model
python -m synthran.cli model run --config synthran/ambient_iot/examples/unicast.yml --output results/unicast/model
python -m synthran.cli model run --config synthran/ambient_iot/examples/adaptive_aloha.yml --output results/adaptive/model
```

The protocol implementations are reusable from `synthran.ambient_iot.protocols`.
Each run emits native Ambient-IoT evidence plus the decoded `events.jsonl` trace.
