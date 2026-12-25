# Invoke through scripts/genus_golden.py in a fresh run directory.
# Each source path is one list element, even if the checkout contains spaces.
if {[catch {
    set top $::env(AEGIS_TOP)
    set clean [expr {$top eq "aegis_aes_top"}]
    set fp [open sources.list r]
    set rtl [split [string trim [read $fp]] "\n"]
    close $fp

    read_libs $::env(AEGIS_LIB)
    if {$::env(AEGIS_LEF) ne ""} {
        read_physical -lef $::env(AEGIS_LEF)
    }
    if {$clean} {
        set_db init_hdl_search_path [list $::env(AEGIS_INCLUDE)]
    }
    read_hdl $rtl
    elaborate $top
    if {$clean} {
        # Record hierarchy before normal optimization can flatten it.
        set names [get_db hinsts .name]
        set fp [open elaborated.rpt w]
        puts $fp [join $names "\n"]
        close $fp
        foreach inst {u_core u_klg u_fic u_rcm u_red u_orc u_tru} {
            if {[lsearch -glob $names "*$inst"] < 0} {
                error "Missing clean instance $inst at elaboration. See elaborated.rpt"
            }
        }
    }
    read_sdc input.sdc

    syn_generic
    syn_map
    syn_opt

    report_area > area.rpt
    report_gates > gates.rpt
    report_timing > timing.rpt
    report_qor > qor.rpt
    write_hdl > ${top}.v
    write_sdc > ${top}.sdc
    if {$clean} {
        # Status bits 5..7 are reserved. Observe the live pins without forcing hierarchy.
        foreach pin {sec_alarm sec_warning} {
            report_timing -to [get_ports $pin] > ${pin}.rpt
        }
        for {set i 0} {$i < 5} {incr i} {
            set pin [format {sec_status[%d]} $i]
            report_timing -to [get_ports $pin] > sec_status_${i}.rpt
        }
    }
} detail]} {
    puts stderr "AEGIS_GENUS_ERROR: $detail"
    exit 1
}
puts "AEGIS_GENUS_COMPLETE"
exit
