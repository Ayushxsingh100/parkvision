# ECO: buffer net _01903_ (driver o211ai_4 _07779_ exceeds max capacitance/slew after routing at ss_100C)
read_liberty $::env(PLATFORM_LIB)/sky130_fd_sc_hd__ss_100C_1v60.lib
read_db $::env(RESULTS_IN)/4_1_cts.odb
read_sdc $::env(RESULTS_IN)/4_cts.sdc
set block [ord::get_db_block]
set net [$block findNet _01903_]
set drv [$block findInst _07779_]
puts "net has [llength [$net getITerms]] iterms"
set master [[ord::get_db] findMaster sky130_fd_sc_hd__buf_6]
set buf [odb::dbInst_create $block $master eco_buf_01903]
set newnet [odb::dbNet_create $block eco_net_01903]
set moved 0
foreach it [$net getITerms] {
  if {[$it isOutputSignal]} continue
  odb::dbITerm_disconnect $it
  odb::dbITerm_connect $it $newnet
  incr moved
}
odb::dbITerm_connect [$buf findITerm A] $net
odb::dbITerm_connect [$buf findITerm X] $newnet
odb::dbITerm_connect [$buf findITerm VPWR] [$block findNet VDD]
odb::dbITerm_connect [$buf findITerm VPB] [$block findNet VDD]
odb::dbITerm_connect [$buf findITerm VGND] [$block findNet VSS]
odb::dbITerm_connect [$buf findITerm VNB] [$block findNet VSS]
set loc [$drv getLocation]
$buf setLocation [lindex $loc 0] [lindex $loc 1]
$buf setPlacementStatus PLACED
puts "moved $moved loads to buffer"
detailed_placement
filler_placement {sky130_fd_sc_hd__fill_1 sky130_fd_sc_hd__fill_2 sky130_fd_sc_hd__fill_4 sky130_fd_sc_hd__fill_8}
check_placement -verbose
write_db $::env(RESULTS_OUT)/4_2_cts_fillcell.odb
