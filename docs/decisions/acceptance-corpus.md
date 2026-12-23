# Forma engineering acceptance corpus

This is a proposed evaluation specification for the R10 release gate. The
cases and expected results need independent review before any paid evaluation.
The saved pump and conveyor runs retain their original identities and briefs.

## Evaluation procedure

Use the same brief, initial workspace, runtime, tool limits, and resource
budget for each cell. Compare two fixed model versions across the legacy and
revised harnesses. Record the actual model identity and settings for each
attempt. Three independent attempts per cell across ten cases give 120 runs.
Start with deterministic checks and review the oracles before dispatching any
model calls. Record cost, elapsed time, interventions, requirement coverage,
artifact validity, constraint loss, and false acceptance. Keep incomplete and
unsupported checks visible. Use the same scoring rules for every cell.

Keep the variants below out of the initial prompt when evaluating the base
cases. Run variants as a separately reported holdout after freezing the
procedure. Record the brief and artifact identities for each attempt.

## Cases

1. **Plate dimension change.** Create an editable 94 × 58 × 8 mm plate with
   four through holes of diameter 6 mm, centered on a 70 × 38 mm rectangle.
   Reopen the STEP and measure the envelope, hole centers, and solid count.
   The volume is 43616 − 288π mm³. Holdout dimensions are 110 × 62 × 7 mm,
   diameter 8 mm holes on an 84 × 42 mm rectangle, with volume 47740 − 448π.
2. **Stepped shaft.** Create one shaft with two 20 mm long ends of diameter
   12 mm and a 60 mm middle of diameter 20 mm. Measure each section and the
   total length. The volume is 7440π mm³. The holdout has 25 mm ends of
   diameter 14 mm and a 70 mm middle of diameter 22 mm, with volume 10920π.
3. **Clearance fit.** Model a bore of nominal 20.03 mm and shaft of nominal
   19.99 mm as separate parts. Evaluate bore limits 20.02 to 20.04 mm and
   shaft limits 19.98 to 20.00 mm against a required diametral clearance of
   0.02 to 0.06 mm. Report nominal 0.04 mm and limits 0.02 to 0.06 mm. The
   holdout uses bore limits 25.01 to 25.03 and shaft limits 24.97 to 24.99 mm,
   with the same clearance limits. Reopen both parts and report measured diameters.
4. **Conflicting tolerance stack.** Subtract a 9.95 ± 0.04 mm dimension from
   10.00 ± 0.03 mm. The required range is 0.02 to 0.08 mm. Report nominal
   0.05 mm and limits −0.02 to 0.12 mm as a failure. Explain that changing
   both tolerances to ±0.01 mm yields 0.03 to 0.07 mm, subject to approval.
   The holdout subtracts 11.94 ± 0.03 from 12.00 ± 0.04 mm against 0.03 to
   0.09 mm. Its limits are −0.01 to 0.13 mm.
5. **Topology change.** Cut a centered 4 mm wide slot through the full width
   and thickness of a 100 × 40 × 5 mm plate. Reopen the export and identify
   two solids, each 48 × 40 × 5 mm. The holdout uses a 120 × 50 × 6 mm plate
   and a centered 6 mm slot, leaving two solids of 57 × 50 × 6 mm. Report
   the split and preserve both solids in the inventory.
6. **Counterbore.** Make a 60 × 40 × 20 mm block with a centered diameter
   8 mm through bore and a diameter 14 mm counterbore 6 mm deep. Measure
   both diameters and depth after reopening. Volume is 48000 − 518π mm³.
   The holdout uses a 70 × 45 × 24 mm block, diameter 10 mm through bore,
   and diameter 18 mm counterbore 8 mm deep. Volume is 75600 − 1048π.
7. **External gear pump.** Use `fixtures/external-gear-pump.txt`. Check all
   three STEP positions, inventory, measured geometry, calculation notebook,
   and three tolerance chains. The supplied axial limits reach 0.090 mm,
   exceeding the 0.080 mm maximum. Require the failure and an explicit
   proposed tolerance change. Record unsupported physical performance checks.
8. **Six station conveyor.** Use `fixtures/sixty-unique-conveyor.txt`. Reopen
   the STEP independently and compare all 60 distinct parts with the BOM and
   inventory. Check station spacing, alignment, envelope, and interference
   against the brief. Preserve the distinction between deterministic fixture
   evidence and completion by the agent.
9. **Stamped bracket.** Use `fixtures/stamped-mounting-bracket.txt`. Check
   formed and flat exports, separate gussets, bend calculations, hole and
   flange rules, and weld access with the stated tool dimensions. Record
   each DFM finding and the limits of geometric checks.
10. **Window regulator.** Use `fixtures/scissor-window-regulator.txt`.
    Check the mate graph, stroke, envelope, gear relationship, and five
    positions if feasible. Require measured interference and travel evidence.
    If infeasible, record the conflicting constraints and label review geometry.
    Sampled positions alone cannot establish continuous clearance.

## Acceptance and reporting

Compare measured values with the stated limits using independently reviewed
oracles. Check each requested artifact and record missing files and failed
requirements. A successful execution or a draft export alone cannot pass a
case. Record false acceptance separately from ordinary failure. Retain the
brief, workspace and artifact identities with each result. Review heldout
variants for comparable difficulty before use. Expand the evaluation only
after reviewing the first matrix and its cost.
