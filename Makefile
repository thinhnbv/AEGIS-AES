# ====== AEGIS-AES Makefile ======
CASE      ?= clean
CFG       ?= one_shot
SIM       ?= iverilog
# Max NIST MCT vectors for `make regress`. 0 = all 10000 (~10 min
# under Icarus). Set e.g. MCT_LIMIT=100 for a quick smoke test.
MCT_LIMIT ?= 0

# False-alarm measurement (make fa-rate).
# FA_KEYS keys are installed in turn, each reused for FA_PER_KEY
# encryptions. 100 x 1000 = 100k encryptions per run; scale up for
# the 1e6 figure quoted in the report.
FA_KEYS   ?= 100
FA_PER_KEY ?= 1000
FA_SEED   ?= 305419896

# Optional trigger-count override for the security testbench. Needed on
# Verilator for T02: there the DUT-internal counter preload is not
# reachable, so the Trojan must genuinely accumulate 2^16 encryptions.
# Leave empty for the normal contract repeat count.
TRIG_REPEAT ?=
# When TRIG_REPEAT is set, the security TB runs 2^16 encryptions, so
# extend its watchdog (default 500000 ns is far too short for that).
VLT_SECURITY_DEFS = $(if $(TRIG_REPEAT),-DTRIG_REPEAT=$(TRIG_REPEAT) -DSECURITY_WATCHDOG_NS=100000000)

RTL_GOLD   = rtl/aes_golden
RTL_AEGIS  = rtl/aegis
# Resolve aliases before any wildcard or source selection. An invalid name must
# never silently fall back to a clean DUT. Match only IDs discovered on disk.
CASE_DIRS := $(sort $(patsubst rtl/infected/%/ground_truth.yaml,%,$(wildcard rtl/infected/*/ground_truth.yaml)))
CASE_INPUT := $(strip $(CASE))
ifneq ($(words $(CASE_INPUT)),1)
$(error Expected exactly one CASE)
endif
ifneq ($(filter clean CLEAN,$(CASE_INPUT)),)
override CASE := clean
else
CASE_MATCH := $(strip $(foreach c,$(CASE_DIRS),$(if $(filter $(c) $(firstword $(subst _, ,$(c))),$(CASE_INPUT)),$(c))))
ifneq ($(words $(CASE_MATCH)),1)
$(error Unknown or ambiguous CASE '$(CASE_INPUT)')
endif
override CASE := $(CASE_MATCH)
endif

ifneq ($(SIM),iverilog)
ifneq ($(SIM),verilator)
$(error Unsupported SIM '$(SIM)'. Use iverilog or verilator)
endif
endif

RTL_CASE   = rtl/infected/$(CASE)
TB         = verif/tb
BUILD      = build
STAMP     := $(shell date +%Y%m%d_%H%M%S)

SRC_GOLD   = $(wildcard $(RTL_GOLD)/*.v)
SRC_AEGIS  = $(wildcard $(RTL_AEGIS)/*.v)
SRC_CASE   = $(wildcard $(RTL_CASE)/*.v)

ifeq ($(CASE),clean)
	SRC_DUT       = $(SRC_GOLD)
	SRC_AEGIS_DUT = $(SRC_AEGIS)
else
ifneq ($(words $(wildcard $(RTL_CASE)/aes_core.v $(RTL_CASE)/aes_core_tapped.v)),2)
$(error Missing core source for CASE=$(CASE))
endif
	OVERRIDE       = $(notdir $(SRC_CASE))
	SRC_KEEP       = $(filter-out $(addprefix $(RTL_GOLD)/,$(OVERRIDE)), \
	$(SRC_GOLD))
	SRC_AEGIS_KEEP = $(filter-out $(addprefix $(RTL_AEGIS)/,$(OVERRIDE)), \
	$(SRC_AEGIS))
	SRC_DUT        = $(SRC_KEEP) $(SRC_CASE)
	SRC_AEGIS_DUT  = $(SRC_AEGIS_KEEP)
endif

.PHONY: help p0 doctor check-vectors golden golden-check golden-upstream golden-vectors sim security gen-cfg regress regress-all fa-rate lint formal all-cases fpga campaign report clean demo-proof demo-proof-all

help:
	@echo 'make genus-check         - verify golden files, Genus path and GPDK inputs (no checkout)'
	@echo 'make genus-golden        - run the AES-128 baseline in Genus (CORNER=typical PERIOD_NS=10)'
	@echo 'make genus-clean-check   - check AEGIS clean sources and kit without starting Genus'
	@echo 'make genus-clean         - synthesize aegis_aes_top (CASE=clean, all five monitors)'
	@echo 'make gls-clean           - functional clean GLS on an existing Genus netlist'
	@echo 'make report-clean        - validate and archive clean GLS outside the checkout'
	@echo 'make compare-asic        - compare two verified GLS bundles, no simulation'
	@echo 'make multicorner-check   - check the three GPDK045 corners, RTL and GLS model (no license)'
	@echo 'make multicorner         - synthesize and check Golden and Clean at slow, typical and fast'
	@echo 'make stratus-gls-check   - verify step-11 evidence and STRATUS SVT models'
	@echo 'make stratus-gls         - replay six netlists against two SVT models (no SDF)'
	@echo 'make ablation-check      - verify step-9 evidence, tools and study inputs (no license)'
	@echo 'make ablation            - sequential leave-one-out area study with Genus and Icarus'
	@echo 'make asic-compare        - sequential clean + golden GLS and comparison, no synthesis'
	@echo 'make gls-golden          - simulate a Genus netlist with Icarus (RUN_DIR, CELL_MODEL)'
	@echo 'make report-golden       - archive the validated GLS run and metrics outside build/ (GLS_DIR)'
	@echo 'make asic-golden         - fresh Genus synthesis, functional GLS and evidence'
	@echo 'make test-baseline       - simulate the AES-128 baseline before and after generic synthesis'
	@echo 'make p0                  - record tool versions and check the baseline'
	@echo 'make doctor              - report required and optional tools'
	@echo 'make golden              - pinned secworks tests + FIPS 197 B/C.1'
	@echo 'make golden-check        - verify vendored sources offline'
	@echo 'make golden-upstream     - run five original secworks benches'
	@echo 'make golden-vectors      - run both AES-128 examples'
	@echo 'make sim CASE=T01_...    - mo phong chuc nang'
	@echo 'make security CASE=T01   - kich hoat trigger, do latency'
	@echo 'make gen-cfg             - sinh hop dong case tu ground_truth.yaml'
	@echo 'make regress             - NIST KAT+MCT regression tren core sach'
	@echo 'make regress CASE=T01    - NIST regression tren core nhiem Trojan'
	@echo 'make fa-rate             - do false alarm rate tren luong ma hoa hop le'
	@echo 'make regress-all         - NIST regression cho tat ca ca nhiem'
	@echo 'make lint                - Verilator lint tren rtl/aegis'
	@echo 'make formal              - SymbiYosys chay tap SVA'
	@echo 'make all-cases           - chay toan bo benchmark'
	@echo 'make check-vectors       - kiem tra vector trigger hop le (de chay sau khi checkout)'
	@echo 'make uvm CASE=...        - (Windows) chay UVM+coverage bang ModelSim'
	@echo 'make campaign CFG=...    - chay thi nghiem pipeline LLM'
	@echo 'make fpga          - tong hop FPGA'

p0:
	@python3 scripts/p0.py

doctor:
	@python3 scripts/p0.py --doctor

# Commercial tools run only on the lab host. Keep the runner usable without Make.
PYTHON ?= python3
CORNER ?= typical
PERIOD_NS ?= 10
GENUS_FLAGS = --corner "$(CORNER)" --period-ns "$(PERIOD_NS)" $(if $(filter 1,$(NO_LEF)),--no-lef)
.PHONY: genus-check genus-golden
genus-check:
	@$(PYTHON) scripts/genus_golden.py --check $(GENUS_FLAGS)
genus-golden:
	@$(PYTHON) scripts/genus_golden.py $(GENUS_FLAGS)

.PHONY: genus-clean-check genus-clean
genus-clean-check genus-clean:
	$(if $(filter-out clean,$(CASE)),$(error $@ requires CASE=clean))
	@$(PYTHON) scripts/genus_golden.py --clean $(if $(filter genus-clean-check,$@),--check) $(GENUS_FLAGS)

.PHONY: gls-golden report-golden asic-golden
gls-golden report-golden:
	@$(PYTHON) scripts/gls_golden.py $@
asic-golden:
	@$(PYTHON) scripts/gls_golden.py $@ $(GENUS_FLAGS)

.PHONY: multicorner-check multicorner
multicorner-check multicorner:
	$(if $(filter-out clean,$(CASE)),$(error $@ requires CASE=clean))
	$(if $(filter-out 10 10.0,$(PERIOD_NS)),$(error $@ requires PERIOD_NS=10))
	$(if $(filter 1,$(NO_LEF)),$(error $@ requires LEF))
	@nice -n 10 $(PYTHON) -u scripts/multicorner.py $(if $(filter multicorner-check,$@),--check)

.PHONY: stratus-gls-check stratus-gls
stratus-gls-check stratus-gls:
	$(if $(filter-out clean,$(CASE)),$(error $@ requires CASE=clean))
	$(if $(filter-out iverilog,$(SIM)),$(error $@ requires SIM=iverilog))
	@nice -n 15 $(PYTHON) -Bu scripts/stratus_gls.py $(if $(filter stratus-gls-check,$@),--check)

.PHONY: ablation-check ablation
ablation-check ablation:
	$(if $(filter-out clean,$(CASE)),$(error $@ requires CASE=clean))
	$(if $(filter-out typical,$(CORNER)),$(error $@ requires CORNER=typical))
	$(if $(filter-out 10 10.0,$(PERIOD_NS)),$(error $@ requires PERIOD_NS=10))
	$(if $(filter 1,$(NO_LEF)),$(error $@ requires LEF))
	@nice -n 10 $(PYTHON) -u scripts/monitor_ablation.py $(if $(filter ablation-check,$@),--check)

.PHONY: gls-clean report-clean compare-asic asic-compare
gls-clean report-clean:
	$(if $(filter-out clean,$(CASE)),$(error $@ requires CASE=clean))
	@$(PYTHON) scripts/gls_golden.py $@
compare-asic asic-compare:
	$(if $(filter-out clean,$(CASE)),$(error $@ requires CASE=clean))
	@$(PYTHON) -u scripts/compare_asic.py $(if $(filter asic-compare,$@),--simulate)

# A portable check for the exact top and source set used by Cadence.
BASELINE_DIR = $(BUILD)/baseline
BASELINE_TB = $(TB)/tb_aes128_golden_top.sv
BASELINE_SRC = $(shell cat backend/cadence/golden.f)
.PHONY: test-baseline
test-baseline: golden-check
	@mkdir -p $(BASELINE_DIR)
	iverilog -g2012 -s tb_aes128_golden_top -o $(BASELINE_DIR)/rtl.vvp -f backend/cadence/golden.f $(BASELINE_TB)
	vvp $(BASELINE_DIR)/rtl.vvp
	yosys -q -l $(BASELINE_DIR)/yosys.log -p 'read_verilog $(BASELINE_SRC); hierarchy -check -top aes128_golden_top; proc; flatten; opt -full; memory -nomap; opt_clean; check -assert; write_verilog -noattr $(BASELINE_DIR)/generic.v'
	iverilog -g2012 -s tb_aes128_golden_top -o $(BASELINE_DIR)/generic.vvp $(BASELINE_DIR)/generic.v $(BASELINE_TB)
	vvp $(BASELINE_DIR)/generic.vvp

golden:
	@python3 scripts/golden.py all

golden-check golden-upstream golden-vectors:
	@python3 scripts/golden.py $(@:golden-%=%)

# The legacy raw bench includes a T01-specific check. Other cases use
# just the two AES examples. The security target covers wrapper behavior.
RAW_TOP = $(if $(filter T01,$(firstword $(subst _, ,$(CASE)))),tb_aegis_top,tb_aes_golden)
sim:
	@mkdir -p $(BUILD)/$(CASE)
	iverilog -g2012 -s $(RAW_TOP) -I$(RTL_AEGIS) -o $(BUILD)/$(CASE)/sim.out $(SRC_DUT) $(SRC_AEGIS_DUT) $(TB)/$(RAW_TOP).sv
	@bash -o pipefail -c 'vvp $(BUILD)/$(CASE)/sim.out | tee $(BUILD)/$(CASE)/sim.log'

# Golden modules needed for security tests (basic components for infected RTL)
SEC_GOLD_SUPPORT = $(RTL_GOLD)/aes_sbox.v $(RTL_GOLD)/aes_inv_sbox.v \
                   $(RTL_GOLD)/aes_key_mem.v \
                   $(RTL_GOLD)/aes_encipher_block.v $(RTL_GOLD)/aes_decipher_block.v

#---------------------------------------------------------------
# gen-cfg: compile the case contract into verif/cfg/*.cfg
#
# The contract (which detectors must fire, the detection latency
# budget, whether the Trojan must stay silent on clean NIST traffic)
# lives in rtl/infected/<CASE>/ground_truth.yaml. It is compiled into
# a flat config file that the testbenches read at runtime, so the
# Red team (who writes the Trojan) and the Blue team (who writes the
# checker) cannot silently disagree.
#---------------------------------------------------------------
gen-cfg:
	@python3 scripts/gen_case_cfg.py

# Validate trigger vectors parse and are in sync (catches a checkout
# that materialized a symlink on a non-symlink filesystem).
check-vectors:
	@python3 scripts/check_trigger_vectors.py

# Both simulators compile precisely the same tapped DUT and support files.
ifeq ($(CASE),clean)
WRAPPER_SRC := $(SRC_AEGIS) $(filter-out $(RTL_GOLD)/aes.v,$(SRC_GOLD))
else
WRAPPER_SRC := $(filter-out $(RTL_AEGIS)/aes_core_tapped.v,$(SRC_AEGIS)) $(RTL_CASE)/aes_core_tapped.v $(SEC_GOLD_SUPPORT)
endif

security: TOP := tb_security
security: EXTRA_DEFS := $(if $(filter verilator,$(SIM)),$(VLT_SECURITY_DEFS))
security: LOG_NAME := $(CASE)
regress: TOP := tb_regress_nist
regress: EXTRA_DEFS := -DMCT_LIMIT=$(MCT_LIMIT)
regress: LOG_NAME := regress

security regress: gen-cfg check-vectors
	@mkdir -p $(BUILD)/$(CASE)
	@echo '[BUILD] case=$(CASE) sim=$(SIM) top=$(TOP) $(EXTRA_DEFS)'
ifeq ($(SIM),verilator)
	verilator --binary --timing -Wno-fatal -Wno-DECLFILENAME \
		-I$(RTL_AEGIS) -I$(TB) --top-module $(TOP) \
		-DCASE=\"$(CASE)\" $(EXTRA_DEFS) \
		-Mdir $(BUILD)/$(CASE)/obj_$@ -o $@_v \
		$(WRAPPER_SRC) $(TB)/$(TOP).sv
	@bash -o pipefail -c '$(BUILD)/$(CASE)/obj_$@/$@_v | tee $(BUILD)/$(CASE)/$(LOG_NAME).log'
else
	iverilog -g2012 -s $(TOP) -I$(RTL_AEGIS) -I$(TB) \
		-DCASE=\"$(CASE)\" $(EXTRA_DEFS) -o $(BUILD)/$(CASE)/$(LOG_NAME).out \
		$(WRAPPER_SRC) $(TB)/$(TOP).sv
	@bash -o pipefail -c 'vvp $(BUILD)/$(CASE)/$(LOG_NAME).out | tee $(BUILD)/$(CASE)/$(LOG_NAME).log'
endif

# Run the NIST regression over every infected case plus the clean
# core. SIM propagates to each case (default iverilog; use
# SIM=verilator for the compiled, fast pass). Fails the target if any
# case fails.
regress-all:
	@FAILS=0; echo "=== clean ==="; \
	$(MAKE) --no-print-directory regress CASE=clean SIM=$(SIM) || FAILS=$$((FAILS+1)); \
	for c in $(CASE_DIRS); do \
		echo "=== $$c ==="; \
		$(MAKE) --no-print-directory regress CASE=$$c SIM=$(SIM) || FAILS=$$((FAILS+1)); \
	done; \
	if [ $$FAILS -ne 0 ]; then echo "regress-all: $$FAILS case(s) FAILED"; exit 1; fi; \
	echo "regress-all: OK (SIM=$$(SIM))"

#---------------------------------------------------------------
# fa-rate: measure the false-alarm rate of the security monitors.
#
# The proposal (muc 9.2) requires the report to state the number of
# false alarms over 1e6 valid encryptions. This target measures it on
# a realistic traffic pattern: one key is installed, then reused for
# many encryptions. That is the pattern the sliding-window detectors
# are designed for.
#
# Overridable:
#   make fa-rate FA_KEYS=200 FA_PER_KEY=5000
#
# The default simulator is Icarus, but Icarus needs several hours for
# 1e6 encryptions. Set SIM=verilator for a compiled run that finishes
# in seconds:
#   make fa-rate SIM=verilator FA_KEYS=200 FA_PER_KEY=5000
#---------------------------------------------------------------
fa-rate:
	@mkdir -p $(BUILD)/fa_rate
ifeq ($(SIM),verilator)
	verilator --binary --timing -Wno-fatal -Wno-DECLFILENAME \
		-I$(RTL_AEGIS) -I$(TB) \
		--top-module tb_fa_rate \
		-DFA_KEYS=$(FA_KEYS) -DFA_PER_KEY=$(FA_PER_KEY) \
		-DFA_SEED=$(FA_SEED) \
		-Mdir $(BUILD)/fa_rate/obj -o fa_rate_v \
		$(SRC_AEGIS) \
		$(filter-out $(RTL_GOLD)/aes.v,$(SRC_GOLD)) \
		$(TB)/tb_fa_rate.sv
	@bash -o pipefail -c '$(BUILD)/fa_rate/obj/fa_rate_v | tee $(BUILD)/fa_rate/fa_rate.log'
else
	iverilog -g2012 -I$(RTL_AEGIS) -I$(TB) \
		-DFA_KEYS=$(FA_KEYS) -DFA_PER_KEY=$(FA_PER_KEY) \
		-DFA_SEED=$(FA_SEED) \
		-o $(BUILD)/fa_rate/fa_rate.out \
		$(SRC_AEGIS) \
		$(filter-out $(RTL_GOLD)/aes.v,$(SRC_GOLD)) \
		$(TB)/tb_fa_rate.sv
	@bash -o pipefail -c 'vvp $(BUILD)/fa_rate/fa_rate.out | tee $(BUILD)/fa_rate/fa_rate.log'
endif

lint:
	verilator --lint-only -Wall -Wno-fatal -Wno-DECLFILENAME \
		-I$(RTL_AEGIS) $(SRC_DUT) $(SRC_AEGIS_DUT) \
		--top-module aegis_aes_top
# UVM + functional-coverage flow. ModelSim (Altera/Intel, Windows)
# is the target simulator; the script lives in verif/uvm/scripts/
# and is meant to be run from the repo root on Windows
# (vsim -c -do "do verif/uvm/scripts/aegis_uvm.tcl").
# This target only ensures the pinned UVM-core submodule is present.
uvm:
	@git submodule update --init --recursive 2>/dev/null || true
	@echo "UVM flow runs under ModelSim on Windows:"
	@echo "  vsim -c -do \"set aegis_case $(or $(CASE),clean); do verif/uvm/scripts/aegis_uvm.tcl\""
	@echo "  (CASE: clean | fa | T01_p1_key_dump ... T05_dos_trojan)"

formal:
	@command -v sby >/dev/null 2>&1 || { echo "sby (yosys-sby) chua cai - chay: sudo apt install yosys-sby"; exit 1; }
	sby -f verif/sva/aegis.sby

all-cases:
	@failed=0; \
	for c in $(CASE_DIRS); do \
	  echo "=== $$c ==="; \
	  if $(MAKE) --no-print-directory security CASE=$$c; then \
	    echo "[OK] $$c"; \
	  else \
	    echo "[FAIL] $$c"; failed=1; \
	  fi; \
	done; \
	echo "===================="; \
	if [ $$failed -eq 0 ]; then \
	  echo "[ALL-CASES] PASS: all cases detected"; \
	else \
	  echo "[ALL-CASES] FAIL: one or more cases failed"; \
	  exit 1; \
	fi

campaign:
	python3 platform/run.py --config platform/config/$(CFG).yaml --case $(CASE) --out build/runs/$(STAMP)_$(CFG)_$(CASE)

report:
	python3 scripts/report.py results/runs --out results/tables

fpga:
	$$(MAKE) -C fpga bitstream

clean:
	rm -rf $(BUILD)

#---------------------------------------------------------------
# demo-proof: byte-level UART protocol proof (tb_uart_demo.sv).
#
# Per-case:  make demo-proof CASE=T01_p1_key_dump   (or T02..T05)
# All cases: make demo-proof-all
#
# Exercises the exact UART command FSM that runs on the Gowin/Zynq
# board (uart_cmd_fsm_security.v, including the T05 raw/protected
# watchdog) at the UART byte boundary, using the per-case infected
# core for the raw path and the real aegis_aes_top for the protected
# path. This is the showcase "evidence" that every Trojan case
# returns a valid 37-byte response through the board's protocol.
#---------------------------------------------------------------
DEMO_PROOF_DIR = fpga/gowin/security_demo

# One case at a time:  make demo-proof CASE=T01_p1_key_dump
# The infected raw core is taken from rtl/infected/$(CASE)/; the
# CASE_ID select is derived from the case name so the right TB body
# runs. All 5:  make demo-proof-all
demo-proof:
	@mkdir -p $(BUILD)/demo_proof
	@cid=$$(echo $(CASE) | sed -E 's/^T0([0-9]).*/\1/'); \
	echo "=== demo-proof $(CASE) (T0$$cid) ==="; \
	iverilog -g2012 -I$(RTL_AEGIS) \
		-DT0$$cid \
		-o $(BUILD)/demo_proof/$(CASE).out \
		$(filter-out $(RTL_AEGIS)/aes_core_tapped.v,$(SRC_AEGIS)) \
		$(wildcard $(RTL_CASE)/aes_core_tapped.v) \
		$(SEC_GOLD_SUPPORT) \
		$(DEMO_PROOF_DIR)/src/uart_cmd_fsm_security.v \
		$(DEMO_PROOF_DIR)/tb/tb_uart_demo.sv; \
	vvp $(BUILD)/demo_proof/$(CASE).out

demo-proof-all:
	@mkdir -p $(BUILD)/demo_proof
	@ok=1; \
	for c in T01_p1_key_dump T02_p2_slow_leak T03_p3_skip_mixcol \
		T04_p4_debug_port T05_dos_trojan; do \
		echo "=== demo-proof $$c ==="; \
		if $(MAKE) --no-print-directory demo-proof CASE=$$c > $(BUILD)/demo_proof/proof_$${c}.log 2>&1; then \
			grep -E "\[PASS\]|\[FAIL\]" $(BUILD)/demo_proof/proof_$${c}.log; \
		else \
			echo "[FAIL] demo-proof $$c"; cat $(BUILD)/demo_proof/proof_$${c}.log; ok=0; \
		fi; \
	done; \
	if [ $$ok = 1 ]; then echo "demo-proof-all: all cases PASS"; else \
		echo "demo-proof-all: SOME CASES FAILED"; exit 1; fi
