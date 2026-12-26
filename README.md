# AEGIS-AES — Trojan-Resilient AES-128 Core with On-Chip Security Monitors

AEGIS-AES wraps the open-source [secworks/aes](https://github.com/secworks/aes) AES-128
core with a set of hardware security monitors that detect malicious modifications
(hardware Trojans) in real time, while the core's standard AES functionality remains
verifiably intact (checked against NIST FIPS-197 vectors).

Start with [P0 reproducible baseline](docs/P0_BASELINE.md). Run `make p0`
from a checkout to generate `build/p0/manifest.json` and per-step logs.
P0 covers the reference core, clean smoke tests and a T01 control. Full
benchmark admission, coverage and latency measurements belong to later phases.

See [the AES-128 lab guide](backend/cadence/README.md) for Genus synthesis, functional
Icarus GLS and evidence. With an existing netlist, run `make gls-golden` followed by
`make report-golden`. For a fresh run use `make asic-golden`. The private evidence
directory sits beside the checkout and survives `make clean`.

For [AEGIS-AES clean synthesis](backend/cadence/README.md#clean), run
`make genus-clean-check && make genus-clean`. The clean netlist, monitor reports
and checksums live under `build/cadence/genus/clean/`, separate from Golden.
With both mapped netlists available, `make asic-compare` runs sequential Clean
and Golden functional GLS, archives both and compares measured latency and QoR.
See [steps 7–9](backend/cadence/README.md#compare) for individual targets and checks.

[Step 10](backend/cadence/README.md#ablation) measures the change in mapped
cell area when omitting one monitor at a time. With the verified step-9
bundles, run `make ablation-check && make -j1 ablation` on the lab host.
The five area differences are conditional and cannot be added together.

[Step 11](backend/cadence/README.md#multicorner) runs six independent
Golden and Clean mappings at slow, typical and fast with a 10 ns clock.
Run `make multicorner-check && make -j1 multicorner` on the lab host.
Review setup violations separately from functional GLS results.

## How it works

```
Layer 3 — FPGA demo (fpga/)          UART host <-> cmd FSM <-> aes_core_tapped
Layer 2 — Security wrapper (rtl/aegis/)  aegis_aes_top: 5 monitors + response unit
Layer 1 — Reference AES core (rtl/aes_golden/)  secworks/aes, unmodified
```

- `aegis_aes_top` wraps `aes_core_tapped`. Five monitors (KLG, FIC, RCM, RED, ORC)
  run **in parallel with the datapath**. The current clean test expects a
  one-cycle delay between the core result and the external valid pulse. A
  Tamper Response Unit (TRU) aggregates their alarms and responds with
  `NORMAL -> SUSPECT -> LOCKDOWN`: key zeroization and output blocking, only
  cleared by a hard reset.
- `rtl/infected/` has eleven case directories. The original five are shown
  below. Each case ships a
  `ground_truth.yaml` that specifies the trigger, payload, and which monitor(s)
  must detect it. `make gen-cfg` compiles these contracts into
  `verif/cfg/*.cfg`, which the testbenches read at runtime.

| Case | Trojan payload | Detected by | `sec_status` |
|---|---|---|---|
| `T01_p1_key_dump` | Ciphertext replaced by the AES key | KLG + ORC | `00010001` |
| `T02_p2_slow_leak` | Key bytes leak after a large encryption count | KLG + ORC | `00010001` |
| `T03_p3_skip_mixcol` | MixColumns skipped at round 5 | RCM + ORC | `00010100` |
| `T04_p4_debug_port` | Unauthorized debug port exposes internal state | FIC + RED | `00001010` |
| `T05_dos_trojan` | Core hangs (denial of service) | RCM + RED | `00001100` |

The [historical report](docs/REPO_GUIDE.md) covers the initial five cases.
Use the per-commit P0 logs for the current smoke tests. The older false-alarm
measurement is a separate experiment.

## Repository layout

| Path | Contents |
|---|---|
| `rtl/aes_golden/` | Reference AES core (secworks/aes), kept unmodified |
| `rtl/aegis/` | Security wrapper: monitors, TRU, and the tapped core interface |
| `rtl/infected/` | Trojan case variants, each with `ground_truth.yaml` |
| `verif/` | Testbenches, NIST vectors, generated case contracts, SVA, pinned upstream tests |
| `fpga/` | Gowin GW5A-25 (ACG525) UART demo: plain AES and raw-vs-protected security demo |
| `docs/` | Architecture, repo guide, testplan, and project roadmap |
| `scripts/` | Vector generation, contract generation, validation helpers |

Detailed per-file notes, build steps, and known gotchas: [docs/REPO_GUIDE.md](docs/REPO_GUIDE.md).

## Requirements

- Icarus Verilog ≥ 11 (`iverilog`/`vvp`) — simulation
- Verilator ≥ 5.x — lint and the fast false-alarm benchmark
- Python 3.10+ with PyYAML, GNU Make, Bash and Git — P0 harness and contracts
- Optional ModelSim / Questa (Windows) — future UVM and coverage work
- Optional: [SymbiYosys](https://symbiyosys.com/) (`sby`) for formal checks

All default targets run from the repository root.

## Quick start

```bash
make doctor                     # check the tools used by the baseline
make p0                         # record evidence from the bounded smoke suite
make golden                     # upstream tests and FIPS 197 Appendix B / C.1
make regress CASE=clean         # NIST FIPS-197 regression (KAT + 10,000 MCT vectors, ~10 min)
make regress CASE=clean MCT_LIMIT=100   # fast smoke test (~6 s)
make security CASE=T01_p1_key_dump      # one Trojan case: trigger it, check the detectors
make all-cases                  # security tests for all discovered cases
make regress-all                # regression on clean + all discovered cases
make fa-rate SIM=verilator      # default workload is 100 x 1,000 operations
make lint                       # Verilator lint of the security wrapper
make formal                     # SymbiYosys bounded model check of the SVA set
```

## UVM status

The current tree has no `verif/uvm/` checkout. A historical environment is
available on [verif/uvm-modelsim](https://github.com/thinhnbv/AEGIS-AES/tree/07a90cef04e1451e64cc748377454f74f719fa26/verif/uvm).
P0 uses self-checking Verilog/SystemVerilog benches and requires no UVM license.

## FPGA demo

Two Gowin GW5A-25 projects under `fpga/gowin/`:

- `aegis_demo` — plain AES-128 over UART (36/37-byte protocol, `fpga/host/test_uart.py`).
- `security_demo` — raw-vs-protected comparison: the same key/plaintext runs through
  an unprotected Trojan-infected core and through `aegis_aes_top`; the host CLI
  (`fpga/host/demo_cli.py`, 0xA5/0x5A protocol) shows the attack succeeding on the raw
  path while the protected path alarms and blocks output.

## Development notes

- Commit convention: work happens on `<type>/<topic>` branches
  (`verif/…`, `rtl/…`, `docs/…`, `fpga/…`) and is merged into `main`.
- `verif/cfg/*.cfg` are generated files — never edit by hand (`make gen-cfg`).
- The trigger vector pairs in `verif/vectors/` are duplicate real files
  (short + full case names); run `make check-vectors` after a fresh checkout.
