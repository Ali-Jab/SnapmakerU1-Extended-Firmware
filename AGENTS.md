# Updating this U1 firmware fork

For upstream updates, identify the custom branch from the installed build or
last accepted candidate. Preserve its local changes when evaluating upstream
develop. The fork's default branch may be older than the printer.

Keep [chamber control](overlays/firmware-extended/43-feature-chamber-pi/README.md)
after the generic purifier overlay. Check the purifier timer, temperature
callback, print events and configuration migration when changing stock bases.
Preserve tuned settings and the separate post-print fan hooks. Keep heater
control out of the exhaust loop pending separate hardware validation.

Run `python3 -B -m unittest scripts.test_chamber_pi` with the existing tests.
Keep the chamber tests and packaged file checks in the
[ARM candidate workflow](.github/workflows/ali-candidate.yaml). If the branch
or base changes, review its branch filters, version and stock image checks.
Confirm the unpacked candidate passes the packaged tests before deployment.
Building a candidate does not authorize flashing, tuning or printer operation.
