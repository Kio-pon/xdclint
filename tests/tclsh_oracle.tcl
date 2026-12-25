# Runs an XDC file in a real Tcl interpreter, with Vivado's commands replaced by
# procedures that print the pin assignments they receive.
proc unknown args {
    set name [lindex $args 0]
    # Vivado takes led[3] and led[*] as names, not as command substitution.
    if {[llength $args] == 1 && [regexp {^(\d+|\*|\d+:\d+)$} $name]} { return "\[$name\]" }
    return ""
}
proc get_ports args {
    set names {}
    foreach arg $args { if {![string match -* $arg]} { lappend names {*}$arg } }
    return [list PORTS $names]
}
proc set_property args {
    set plain {}
    set pairs {}
    for {set i 0} {$i < [llength $args]} {incr i} {
        set arg [lindex $args $i]
        if {$arg eq "-dict"} { set pairs [lindex $args [incr i]] } else { lappend plain $arg }
    }
    if {$pairs eq ""} {
        set pairs [lrange $plain 0 1]
        set plain [lrange $plain 2 end]
    }
    set objects [lindex $plain 0]
    if {[lindex $objects 0] ne "PORTS"} { return }
    foreach {name value} $pairs {
        if {[string toupper $name] ni {PACKAGE_PIN LOC}} { continue }
        foreach port [lindex $objects 1] { puts "[string toupper $value]\t$port" }
    }
}
if {[catch {source [lindex $argv 0]} message]} { puts "ERROR\t[lindex [split $message \n] 0]" }
