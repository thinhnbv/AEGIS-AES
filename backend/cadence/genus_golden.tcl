# Invoke through scripts/genus_golden.py in a fresh run directory.
# Each source path is one list element, even if the checkout contains spaces.
if {[catch {
    set top aes128_golden_top
    set fp [open sources.list r]
    set rtl [split [string trim [read $fp]] "\n"]
    close $fp

    read_libs $::env(AEGIS_LIB)
    if {$::env(AEGIS_LEF) ne ""} {
        read_physical -lef $::env(AEGIS_LEF)
    }
    read_hdl $rtl
    elaborate $top
    read_sdc input.sdc

    syn_generic
    syn_map
    syn_opt

    report_area > area.rpt
    report_gates > gates.rpt
    report_timing > timing.rpt
    report_qor > qor.rpt
    write_hdl > aes128_golden_top.v
    write_sdc > aes128_golden_top.sdc
} detail]} {
    puts stderr "AEGIS_GENUS_ERROR: $detail"
    exit 1
}
puts "AEGIS_GENUS_COMPLETE"
exit
