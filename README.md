# xdclint

xdclint checks the pin constraints of a Vivado project against the ports of its
top-level module. It reads the `.xdc` files and the Verilog, SystemVerilog or
VHDL source directly, so it needs neither Vivado nor a licence and can run in
CI.

## The problem

When an XDC file names a port that the design does not have, Vivado prints
`No ports matched`, skips the constraint and carries on. The port that should
have had the pin is then reported as unconstrained (`UCIO-1` or `NSTD-1`) when
the bitstream is generated, after synthesis and implementation have run. A course
page at Brigham Young University
[explains these messages to students](https://byu-cpe.github.io/ecen320/documentation/error-messages).

Some mistakes do not stop the build at all. In one published library,
[64 pin constraints had no effect](https://github.com/slaclab/axi-pcie-core/issues/258)
because of a brace in the wrong place, and
[a missing bracket](https://github.com/slaclab/axi-pcie-core/issues/259) dropped
the constraints that came after it.

These are spelling mistakes, and they can be found by reading the files.

## Example

[`examples/blink.sv`](examples/blink.sv) has the ports `clk`, `rst_n`,
`btn[1:0]` and `led[7:0]`. This is the output for a constraints file with
mistakes in it:

```
$ xdclint examples/blink.sv examples/blink_bad.xdc
examples/blink.sv:4:1: error: port 'clk' has no package pin [unpinned-port]
examples/blink.sv:5:1: error: port 'rst_n' has no package pin [unpinned-port]
examples/blink.sv:7:1: error: bits 0, 7:4 of port 'led' have no package pin [unpinned-port]
examples/blink_bad.xdc:2:68: error: top module 'blink' has no port 'Clk'; the port is 'clk' and names are case-sensitive [unknown-port]
examples/blink_bad.xdc:5:1: error: pin U18 is given to 'btn[1]', but 'btn[0]' has it at line 4 [pin-conflict]
examples/blink_bad.xdc:7:41: error: malformed port name 'led[0': the brackets do not match, so no port is selected [syntax]
examples/blink_bad.xdc:8:1: warning: 'led[1]' has a package pin but no IOSTANDARD [no-iostandard]
examples/blink_bad.xdc:8:51: error: a comment after a command needs a semicolon first (';#'); without it the comment is passed to the command as arguments [trailing-comment]
examples/blink_bad.xdc:11:41: error: 'led[8]' does not exist: 'led' is declared [7:0] [index-range]
8 errors, 1 warning in 'blink'
```

The exit status is 0 without errors, 1 with errors, and 2 if the check could not
run.

## Install

Python 3.10 or later is required. There are no other dependencies.

```
pip install git+https://github.com/Kio-pon/xdclint
```

To run it once without installing it:

```
uvx --from git+https://github.com/Kio-pon/xdclint xdclint --help
```

## Use

Give it the XDC files, in the order in which Vivado reads them, and the file with
the top-level module:

```
xdclint constraints/pins.xdc constraints/timing.xdc rtl/top.sv
```

Directories are searched for XDC and HDL files, leaving out the ones that Vivado
generates, such as `project.runs`. If more than one module could be the top,
xdclint lists them and asks for `--top NAME`. Without any HDL file it runs the
rules that need only the XDC.

| Option | Meaning |
|---|---|
| `--top NAME` | the top-level module or entity |
| `--param NAME=VALUE` | override a parameter or generic of the top module |
| `--define NAME[=VALUE]` | define a Verilog macro |
| `--ignore RULE` | turn a rule off |
| `--ignore-port GLOB` | skip matching ports, for example `'ddr3_*'` when an IP core places them |
| `--strict` | exit with 1 on warnings too |
| `--format text\|json\|github` | output format |

### Rules

| Rule | Severity | Finds | Needs HDL |
|---|---|---|---|
| `syntax` | error | Tcl syntax errors, and port names with unmatched brackets | no |
| `trailing-comment` | error | a comment after a command without `;` before the `#` | no |
| `unsupported-command` | warning | Tcl such as `foreach` or `if`, which [UG903](https://docs.amd.com/r/en-US/ug903-vivado-using-constraints) does not allow in XDC files | no |
| `pin-conflict` | error | one package pin given to more than one port | no |
| `pin-reassigned` | warning | a port given a second, different pin | no |
| `no-iostandard` | warning | a pin without an `IOSTANDARD` | no |
| `unknown-port` | error | a constraint on a port that does not exist | yes |
| `index-range` | error | a constraint on a bit outside the declared range | yes |
| `unpinned-port` | error | a top-level port, or some of its bits, without a pin | yes |

### GitHub Actions

Findings are shown as annotations on the pull request.

```yaml
- uses: actions/checkout@v7
- uses: Kio-pon/xdclint@v0.1.0
  with:
    paths: |
      constraints/*.xdc
      rtl/top.sv
    top: top
```

### pre-commit

```yaml
- repo: https://github.com/Kio-pon/xdclint
  rev: v0.1.0
  hooks:
    - id: xdclint
      args: [constraints/pins.xdc, rtl/top.sv]
```

### Python

```python
import xdclint

report = xdclint.check(["pins.xdc"], ["top.sv"], top="top")
for finding in report.findings:
    print(finding.path, finding.line, finding.rule, finding.message)
```

## Limits

xdclint was written from AMD's documentation. Its results have not been compared
with a Vivado run.

- It has no database of FPGA parts. It cannot tell whether a pin exists on your
  package, belongs to a bank with the right voltage, or can carry a clock.
- It evaluates `set`, `list`, `expr` and `get_ports` with names and wildcards. If
  pins or I/O standards are set in another way, for example in a loop or with
  `get_ports -filter`, it skips the rules that depend on them and prints a note.
- Constraints that are scoped to a module or an IP core are not supported.
  Check only the files that apply to the top level.
- Structs, records, interfaces and ports whose width depends on a package are
  matched by name only.
- `no-iostandard` skips differential pairs, because transceiver pins have no
  `IOSTANDARD` and always come in pairs. `unpinned-port` accepts a pair if its P
  half has a pin, because some board files name only that one. Pairs are
  recognised by name: `clk_p` and `clk_n`, or `rxP` and `rxN`.
- The `DDR_*` and `FIXED_IO_*` ports of a Zynq-7000 processing system are not
  reported as unpinned.

## How it was checked

Version 0.1.0 was compared with other tools and run on public repositories.

- Tcl: on 351 XDC files with 11,094 pin assignments, it read the same assignments
  as Tcl 8.6, except in five broken files, and it reported all five. 27 of the 351
  are Digilent's master files with the pins uncommented.
- Ports: for 260 Verilog and SystemVerilog modules with 2,832 ports, it found the
  same names and ranges as Verilator 5.032. The VHDL reader has only been checked
  by the tests and by running it on projects.
- Known bugs: in
  [axi-pcie-core at 151fce9](https://github.com/slaclab/axi-pcie-core/tree/151fce9e83e34a2b928d68c0d268d80425e6e49f)
  it finds the mistakes that the maintainers describe in issues 258, 259, 263 and
  264. After their fixes it reports nothing for the same files.
- False alarms: 175 pairs of an XDC file set and a design were taken from
  [verilog-ethernet](https://github.com/alexforencich/verilog-ethernet),
  [projf-explore](https://github.com/projf/projf-explore),
  [neorv32-setups](https://github.com/stnolting/neorv32-setups) and the
  [openXC7 demo projects](https://github.com/openXC7/demo-projects). It passed 163,
  asked for `--top` in 5, and reported something in 7. All reports in those 7
  matched the source when read by hand.
- Missed faults: 2,899 single mistakes were put into the 163 passing designs, such
  as a renamed port or a deleted pin. It found 2,799. The other 100 were deleted
  pins of the N half of a differential pair, which it accepts on purpose.

## Related tools

- [tclint](https://github.com/nmoroze/tclint) checks and formats the Tcl in XDC
  files. It does not read HDL.
- [xdc-guard](https://github.com/SanjayVn/xdc-guard) generates, checks and draws
  constraints for one board, the Nexys A7-100T.

## Licence

MIT. See [LICENSE](LICENSE).
