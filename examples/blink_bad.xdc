# Seven mistakes, one per block. Compare with blink_good.xdc.
set_property -dict {PACKAGE_PIN W5 IOSTANDARD LVCMOS33} [get_ports Clk]

set_property -dict {PACKAGE_PIN U18 IOSTANDARD LVCMOS33} [get_ports {btn[0]}]
set_property -dict {PACKAGE_PIN U18 IOSTANDARD LVCMOS33} [get_ports {btn[1]}]

set_property PACKAGE_PIN U16 [get_ports {led[0}]
set_property PACKAGE_PIN E19 [get_ports {led[1]}] # second LED
set_property PACKAGE_PIN U19 [get_ports {led[2]}]
set_property PACKAGE_PIN V19 [get_ports {led[3]}]
set_property PACKAGE_PIN W18 [get_ports {led[8]}]
set_property IOSTANDARD LVCMOS33 [get_ports {led[2] led[3]}]
