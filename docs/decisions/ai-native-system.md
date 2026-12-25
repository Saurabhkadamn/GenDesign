# The AI-native design system

Status: accepted, 25 December 2026, second version. It covers the ten parts the product owner agreed to, plus the shared
base they all need (4.11). An independent review of the first version found faults in its core structure; section 10 lists
them. "Tested" means a small experiment outside the product (section 8).

**The safe base (4.1) is built and tested on one computer.** It is not published yet:

- Permanent face and edge IDs (`runtimes/python/identity.py`, `topology.py`) and permanent numbers for holes, points and sketch
  shapes (`studio/model.py`).
- Jobs that continue on a new machine when one is lost, and long jobs on private servers.
- Finished steps shared between machines (`runtimes/python/steps.py`), privately per project. A long rebuild may continue in the next run.
- An amount of AI money for each request, not a fixed number of steps (`studio/spend.py`).
- A worse version never replaces a better one (`studio/versions.py`). Every working step of a chat is a restore point.
- Proof after every shape step (`feature_engine.py`, `walls.py`): valid solid, expected volume, stored tolerance, pieces, walls.

The eight hard cases of section 2 are tests on a draft of the record (`studio/record.py`, `tests/test_record.py`); the application
does not use that draft yet. Everything else in this document is a design decision, not code.

**Known limits of the base.** Separate components are not built in parallel yet. Sharing between machines was tested with separate
folders on one computer, not on the hosted service. A project's own `code` feature could write wrong shapes into that project's
saved steps, so the independent checker (4.2) must build without them. The wall test has a time limit and says so when it is reached.

## 1. The idea

SOLIDWORKS was made for a person who places every part and judges every result. We are making a system where an AI does
the design work, so the software must supply what an AI lacks: exact numbers, memory, and an honest judge.

| Role    | Who     | May do                                                   | May never do                                                  |
| ------- | ------- | -------------------------------------------------------- | ------------------------------------------------------------- |
| Decide  | AI      | State intent: "seat this shaft in two bearings for 3 kN" | Type a number that software can look up, measure or calculate |
| Compute | Engine  | Positions, sizes, shapes, formulas                       | Guess when a reference is unclear                             |
| Judge   | Checker | Say pass, fail or not checked, with the reason           | Take orders from the AI                                       |
| Approve | Person  | Change a requirement, accept a risk, release             | Be skipped                                                    |

Many faults in our hard tests came from a broken line in this table: typed positions (screws 7 mm beside their holes),
self-written formulas (77 MPa instead of about 1,200), self-approved clashes, and self-written claims (14 baffles that
did not exist). Other failures had other causes: machines that expired, answers cut off, and missing tools such as tube frames.

## 2. The connection: our central building block

In real machines, faults sit where parts meet. In other CAD programs that meeting is spread over a mate, two hole
features, a library part, a note, a drawing fit and a simulation contact. Nothing keeps them equal.

Here it is one object. The AI says what is connected and why. The engine makes everything else from it.

```json
{
  "id": "output_support",
  "kind": "bearing_arrangement",
  "because": "R4",
  "members": [
    {
      "part": "carrier",
      "role": "shaft",
      "at": "journal_axis",
      "station": "shoulder_a",
      "change": "cut"
    },
    {
      "part": "case",
      "role": "housing",
      "at": "output_axis",
      "station": "seat_a",
      "change": "add_and_cut"
    }
  ],
  "positions": [
    { "id": "left", "role": "fixed", "bought": { "family": "deep_groove", "size": "6206" } },
    { "id": "right", "role": "floating", "bought": { "family": "deep_groove", "size": "6206" } }
  ],
  "locates": ["radial", "axial"],
  "load": { "from": "loadcase.output_shaft" },
  "life": { "from": "R4" }
}
```

| Field          | Rule                                                                                                                                                                                            |
| -------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `members`      | Any number of parts, each with a role, a reference and a **station**: where along the axis. The station comes from the skeleton or an existing face, never from the shape this connection makes |
| `change`       | `cut`, `add_and_cut` or `verify_only`. A bought or imported part can be checked without being changed                                                                                           |
| `locates`      | Which freedoms this connection fixes. It can be none: 2 dowels locate a cover, its 12 screws only clamp                                                                                         |
| `pattern`      | One connection used many times. Each copy keeps its own number when the count changes                                                                                                           |
| `group`        | Things that belong to several joints together: bolt circle with gasket, bearing stack with preload, lip with snaps                                                                              |
| `load`, `life` | Point to a requirement, load case or result. A number typed by the AI is an **assumption** and can never give "pass"                                                                            |
| `stage`        | When it is made: before welding, after welding, after bolting together                                                                                                                          |

| One connection makes      | Example for a bearing arrangement                                              |
| ------------------------- | ------------------------------------------------------------------------------ |
| Position                  | Bearings on the axis at their stations; one side held, the other free to slide |
| Shape in the parts        | Journal, shoulder, housing bore, ring groove, corner relief                    |
| Bought parts              | Bearings and rings, also in the parts list                                     |
| Freedom                   | The shaft turns; it cannot slide                                               |
| Calculation and load path | Bearing life, static load, supports in the strength study                      |
| Drawing data              | Fits, roundness and surface finish of the seats                                |
| Assembly step             | Direction in, direction out, tool space                                        |

Kinds: bolted, stud, rivet, dowel, press fit, rolling bearings, plain bearing, key, spline, retaining ring, shaft seal,
O-ring, gasket, gear mesh, worm mesh, rack, lead screw, linear guide, belt, chain, coupling, spring seat, weld, solder,
glue, snap, clamp, pipe flange, hinge, slide, ball joint, plain contact, and **custom**. A custom connection is allowed,
but its missing parts are "not checked", never "pass".

**Sizes and overlaps.** Parts are modelled at nominal size. A fit is stored as data, so a press fit has no overlap in the
model; its tightness is calculated. Parts that change shape (O-ring, seal lip, gasket, snap hook, spring) have a free
shape and an installed shape. An overlap can be explained only by a named region of a connection whose own checks pass.

If a hole moves, the screw, its thread, its calculation, its drawing note and its clearance check move with it.

### Eight hard cases this must carry

| Case                                    | How it is written                                                                                                                                     |
| --------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| Crankshaft in split bearings            | Plain bearing with members block, cap, shells, shaft; bore made in stage "after bolting"; five stations on one axis; one of them takes the axial load |
| Bolt through three parts with gasket    | Bolted pattern with ordered members; gasket load and its two thicknesses belong to the group                                                          |
| Frame machined after welding            | The welded group owns the later cuts. Two stages, two drawings                                                                                        |
| Bearing stack with preload              | One arrangement with fixed and floating positions; preload belongs to the arrangement                                                                 |
| New seat in an imported housing         | Reference picked on a numbered face; `add_and_cut`, or `verify_only` for a bought housing                                                             |
| Snap-fit enclosure                      | The lip locates; the snaps only hold; hook strain is calculated from free to bent shape                                                               |
| 12 screws on a circle from the skeleton | One pattern with numbered copies; `locates` is empty                                                                                                  |
| Any single bearing                      | Station given by the skeleton, so the shoulder is a result and not a circle                                                                           |

Each is an automatic test (`apps/api/tests/test_record.py`), together with broken copies that must be refused. The tests
check the format, the order of work and the rules. They do not make geometry yet. Writing them changed the format once: a
stage belongs to the parts that are cut together, because the split bore is cut in the bolted group while the journals are
cut in the shaft alone. They also showed an open question: a cut in a part that is used in several places shows in all of them.

## 3. The design record, version 2

One typed record is the truth. Chat, screen, engine, checker, drawings and exports all read it.

| Section                               | Holds                                                                        | Written by                                                               |
| ------------------------------------- | ---------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| `requirements`                        | Number, revision, the customer's own words, source, limit, how it is checked | AI proposes; person confirms; then locked. A change makes a new revision |
| `loadcases`                           | Forces, speeds, temperatures and where they come from                        | AI proposes; person confirms                                             |
| `materials`                           | Material, condition, strength values, and the source of each value           | Library; person. An AI value is an assumption                            |
| `components`                          | Part, group or bought part, with stages. A group can own features            | AI, person                                                               |
| `occurrences`                         | Where a component is used; groups inside groups; flexible groups             | AI, person                                                               |
| `skeleton`                            | Main axes, planes, stations and interface sizes that drive many parts        | AI, person                                                               |
| `connections`                         | Section 2                                                                    | AI, person                                                               |
| `parameters`, `variants`              | Values, formulas, size tables, left and right versions                       | AI, person                                                               |
| `features`                            | The tree inside one component, each step with a named result                 | AI, person                                                               |
| `calculations`, `studies`, `drawings` | Inputs only, never results                                                   | AI, person                                                               |
| `decisions`                           | Assumption or choice, reason, who made it                                    | AI, person                                                               |

**One fixed order, so nothing goes in a circle:** skeleton, base shapes, connection cuts, later features, positions,
later stages, evidence. A step may read only earlier steps. A result never changes a size by itself: sizing gives a
proposed edit, which is then a normal edit.

**Results are not in the record.** They live in a separate evidence store. The key holds everything the result depended
on: the parts, their neighbours, connections, variant, stage, table edition, engine and checker version. If any of these
changes, the evidence is "stale" by itself. The measured value and the verdict are stored apart, so a changed limit needs
only a new verdict. The AI has no tool that writes evidence, limits after locking, or waivers.

**Working in parallel.** A group has one owner at a time. A worker sends a change proposal based on a version. A connection
between two groups belongs to their parent, not to either worker. A merge step joins proposals and rebuilds; if two
touch the same thing, it stops and says so. Today one project runs one job and refuses an old base, so this is new work.

**Old designs keep working.** Version 1 opens as version 2. Bodies that share features stay together in one component with
several bodies, because they cannot be built apart (tested). Typed positions stay and are shown as "not joined". A test
must open every saved v1 design and give the same volume.

The present limits (400 features, 1 MB for a whole design) become limits per component.

## 4. The ten parts

Each part has the same four lines: today, build, AI-native point, finished when.

### 4.1 Safe base

**Before this work.** Job steps are saved in the database, which is good. But a CAD machine ends after 30 minutes, and a
machine that dies during a command (exit code 143) is not retried. One chat has 80 steps, answers stop at 16,000 tokens, a
rebuild must end in 240 seconds, and one project runs one job. Finished features are cached, but only on that machine.

**Build**

- _Disposable machines._ Any lost machine means: take a new one, load the cache, repeat the step. A step has a key, so
  repeating it cannot save twice. Replace a machine before its time ends.
- _Shared cache._ Store built components privately per customer, so a new machine starts warm.
- _Long commands._ Start, save the process number, look again later. `execution.py` already has `start_execution` and
  `inspect_execution`, but the studio does not use them and `validate_command` refuses anything above 300 seconds. The
  private-server setting for longer rebuilds meets the same limit, so it cannot work today.
- _Budgets per task, not per chat._ Use the answer limit of the connected model, with the price reserved as now.
- _Never lose the best._ Every working step is a restore point. The open version changes only if the new one is not
  worse. "Worse" compares, in order: does it build, required checks failed, required checks not done. Mass or price
  never decides this alone. A person can always choose another version.
- _Proof after every shape step._ Expected volume range, valid solid, stored tolerance, wall above zero, number of pieces.
- _Identity that survives._ Every face gets an ID when it is born: the feature, the sketch line or face that made it, and
  the copy number in a pattern. The geometry engine's own history then carries the ID through every later step: changed,
  split, joined or deleted. An edge is where two such faces meet. Role words like "top" are labels for people and the AI,
  never the identity. Imported faces get numbers at import. If an ID is gone, the software says "lost" and offers a
  person or the AI a choice; it never takes the nearest face. Split faces return all pieces. Each step must end with an ID on
  every face. Where the engine's history is silent, the feature names the face by its own rule, or reports it. (Tested.)
- _Speed._ Measure each solid once (tested: 6.7 to 2.9 s for 50 features). Build separate components in parallel.

**Finished when** killing the machine at any random moment, 200 times, loses no saved step and creates no double version;
and 0 silently wrong references in 9 kinds of edits on parts with 10, 50 and 200 features, including equal-height faces, redrawn sketches, patterns and
imported parts.

### 4.2 Independent checker

**Today.** The AI writes its own checks, can call `allow_overlap` on any pair, and `finish` saves without looking at
clashes or checks.

**Build**

- A separate process with its own code. It reads the exported file and the record, not the AI's words.
- Rules that need no knowledge of the task (tested on our own failed designs): loose parts, unexplained overlaps, parts
  with no connection, paper-thin walls, free movement that no connection explains.
- Rules from connections: screw in its hole, thread length, edge distance, shoulder height, tool space, removal path.
- Rules from the process: draft, minimum wall, bend radius, drill depth, tool reach.
- Rules from requirements: each one is bound to a measurement, calculation, study, or a person.
- Three results: **pass, fail, not checked**. Out of time means "not checked". Each fail says where, how much, and which
  kinds of change can cure it.
- `allow_overlap` leaves the AI's tools. Permission comes from a connection, only inside its own region, and only after that
  connection's own checks pass. Calling a clash a "press fit" therefore does not hide it.
- Limits come from sourced materials. Today the AI can type its own material strength, and the simulation uses it.
- Requirements are confirmed with the customer's words beside each limit. Words that no requirement covers are listed.
- The verdict block at the end of a chat is written by software from evidence. The AI writes only the explanation.
- `finish` never throws work away. It saves as **complete** if every required item passes, otherwise as **draft**, with
  the open items listed.

**Finished when** it finds all of at least 300 planted faults that its author did not write or see; clean designs average less
than one false alarm per design; and a fixed set of cheating attempts, repeated by an AI told to cheat, turns nothing green.
Every new trick found is added to the set.

### 4.3 Assemblies

**Today.** Parts are placed by typed position and rotation. A qualified joint solver exists in the repository, but the
studio does not call it.

**Build** our own solver (tested: closed four-bar, gear train, conflict naming, 1,000 parts). Simple chains are placed
directly and exactly; the numeric solver handles closed loops. A mechanism that can be assembled in two ways stores which
way is wanted, and a flip is an error (tested: from a bad start the solver flipped in 15 of 40 cases). It reports freedom left, repeated rules and the smallest
group of rules that fight. All basic, limit and mechanical joints; gear, rack, screw, belt and cam relations. Groups,
flexible groups, skeleton, variants, mirrored parts, reference-only parts, exploded views, motion with moving clash check.
Every joint is measured again from the finished shapes. The old solver is a partial second opinion: it knows five joint
kinds, 100 moving parts and 0.0001 mm. For the rest we need another solver.

**AI-native point.** The AI never sends x, y, z for a part that touches another part. A bare position is possible, but
the checker reports it as "not joined".

**Finished when** joints are within 0.000001 mm and 0.00000001 rad; freedom is right for ten known mechanisms,
measured at neighbouring positions too, because a special position gives a wrong count (it is reported as "singular"); a
wrong rule is named, not hidden; and 1,000 parts with mixed joints and loops solve in under 30 seconds.

### 4.4 Standard parts

**Today.** Hole sizes M2 to M30 and one gear feature.

**Build** our own tables with source, edition, date and a second check for each value. Order: screws, nuts, washers;
bearings; keys, rings, pins; O-rings, shaft seals; tubes and beams; pipe and flanges; belts, chains, springs, couplings,
linear guides. Each family brings its shape, its seat rules and its checks. Company parts and supplier files use the same
form. A missing size means asking for the value with its source, never inventing it.

**AI-native point.** The AI gives the need (load, speed, life, space). The software returns the sizes that fit, with the
reason each other one fails.

**Finished when** every table value has two sources, every size builds, and every family's seat passes the checker.
**Blocked by** permission for DIN and ISO tables (section 7).

### 4.5 Trusted formulas

**Today.** Free formulas with units as labels only.

**Build** a library of functions. Each has typed units, a valid range, a source, and at least two published examples as
tests. Inputs come from geometry, tables or requirements, not from typing. Results show formula, inputs, range and
source. First: bolts, shafts, bearings, gears, keys, press fits, contact stress, welds, springs, beams, buckling,
pressure parts, belts, fatigue. An own formula by the AI stays possible, always marked "not checked".

**AI-native point.** Connections call their formulas automatically, so a forgotten calculation shows as "not checked".

**Finished when** all examples agree within 0.5% or the printed rounding, a wrong unit is refused, and a value outside the
range gives "not checked".

### 4.6 All shape tools

**Today.** 26 features.

**Build**, with the everyday tools first in each group:

- _Solids:_ up to a face, thin, rib, variable, face and full-round fillets, guided loft and sweep, helix, threads, wrap and text,
  reference planes and axes, 3D sketches, curves, sketch, curve, table and fill patterns, split, scale, full hole tool.
- _Sheet metal:_ one part with two states, folded and flat. Flange, hem, jog, corner, relief, rip, tab and slot, bend tables.
- _Frames:_ lines plus a section. Trims, mitres, end caps, gussets, welds and cut list follow. The lines stay in the
  record, because the strength calculation needs them.
- _Surfaces:_ fill, trim, extend, join, offset, thicken, replace face, smoothness measurements.
- _Moulds and plastic:_ boss, lip, snap, vent, draft and undercut check, parting line, shut-off, core and cavity.

Every feature needs: an expected result range, named faces, plain failure reasons, a fuzz test and one published or exact
example. Special `code` features stay, but faces they make have no role names until the author gives them.

**AI-native point.** The AI sees a short list of tools and opens the full description when it needs one. A long list in
every message would cost tokens and confuse it.

**Finished when** each feature passes 3,000 random cases with 0 silently wrong results, judged by an exact answer or, where none
exists (lofts, blends), by measured properties such as radius, tangency and volume range, and by a second engine.

### 4.7 Simulation

**Today.** Strength, vibration, buckling and steady heat, very accurate on thick parts. It failed on a 2 mm plate and is
slow on tubes. All touching parts count as glued.

**Build.** The software chooses the method from the record: frames as beams, sheet metal as shells, thick parts as solids,
connections as bolts, bearings, contact or welds. This avoids guessing thin walls back from a finished shape. Imported
thin parts need normal meshing. Then fatigue, plastic behaviour, impact, time-based heat, tolerance stack-up, automatic
sizing and weight reduction, and flow later as its own engine. Contact and shells use proven open solvers as separate
programs. We write the set-up and the checks around them.

Every result needs: force balance, three mesh sizes, and a simple formula beside it where one exists. A sharp corner is
"not checked", never "pass".

**AI-native point.** Loads and supports come from requirements and connections. The AI may add a load case, not remove one.

**Finished when** the NAFEMS set is within 1 to 3%, Hertz contact within 5%, shell and beam benchmarks within 2%, and two
solvers agree on ten real assemblies.

### 4.8 Drawings and inspection

**Today.** Main views, simple sections, dimensions, tolerances, datums, frames, parts list; PDF, DXF, SVG.

**Build.** Detail, broken, partial, auxiliary and exploded views; fits, finish, weld and hole notes; centre lines;
revision, hole, bend and weld tables; company templates; comparison; tolerances inside STEP; numbered inspection lists
and first-article reports.

**AI-native point.** A drawing is a view of the record. Fits come from connections, so a drawing cannot disagree with the
model. The AI proposes which dimensions matter; a rule checks that the part is fully defined, once and only once.

**Finished when** an independent engineer can make the part from the sheet alone, for 20 varied parts, and planted
drawing errors are found.

### 4.9 The AI engineer

**Today.** One model, seven tools, no view of its own design, and one growing chat.

**Build**

- _Planner_ (strong model): requirement list, questions in one batch, groups, interfaces, skeleton, risk list.
- _Worker_ (cheaper model where tests allow): one group at a time, with fixed interfaces. It sees its own group and the
  interfaces, not the whole machine. Groups can run side by side.
- _Critic_ (separate chat): sees requirements, evidence and pictures, not the worker's reasoning. It can open a finding.
  It cannot close one; only the checker or a person can.
- _Tools:_ find part, connect, edit shape, measure, look (rendered and cut views), check, calculate, simulate, test
  motion, draw, restore, read handbook, ask, finish.
- _Handbooks:_ short, one per machine element, opened at the moment of use and written by us from licensed knowledge.
- _Memory:_ the record is the memory. Old chat can be dropped without losing a decision.
- _Loop rule:_ the same check failing three times goes to the strong model; then to the person, with the evidence.

**For the person:** see the plan before work starts, preview what a change touches, click a face and ask, see the
evidence beside each claim, stop at any time.

**Finished when** gains are measured, not assumed: each piece switched on alone, same problems, same model, at least
ten runs, with the target written down before the run. A piece that does not help is removed.

### 4.10 Company tools and packs

**Build** states (draft, in review, released, replaced), approval by named people, where-used, search, templates, compare,
viewer links, company sign-in, activity log, a programming interface, and hiding features on export.

A **pack** adds shapes, parts, connections, rules, formulas, handbooks and tests, and changes nothing in the core. Wiring,
pipes, machining, composites, cost, scans, boards, rendering and manuals are packs. If a pack needs a core change, the
pack interface is wrong and we fix that first.

**Finished when** three very different packs work with no core change, and any change to a released version is detected by its
signature. On a customer's own server we can prove tampering, but not prevent it.

### 4.11 Shared base: files, materials and size

The review showed that these had no home. All ten parts need them.

- _Files:_ import, repair, report of what was lost, and replacing a supplier file while keeping face numbers. Replacement
  matches old and new faces by shape and neighbours; every unsure match is asked, not guessed.
- _Materials:_ values with condition, temperature, source and allowed use. Finishes, coatings and thicknesses.
- _Units:_ mm inside; inch and other units for input, screen, drawings and formulas.
- _Size:_ light display, partial loading, simplified groups, and background work for machines with thousands of parts.
- _Measuring:_ distance, section, thickness, curvature, moments of inertia, for person, AI and checker alike.
- _Operation:_ private-server upgrade, backup, restore and moving a design between servers.

**Finished when** 100 real files from many programs import with a correct loss report, a 5,000-part machine opens and turns
smoothly, and a backup restores on a clean server.

### 4.12 Where every capability belongs

The gap list has 498 capabilities in 37 areas. Every area has one home:

| Home                     | Areas of the gap list                      |
| ------------------------ | ------------------------------------------ |
| 4.1 Safe base            | 36 (administration) with 4.11              |
| 4.2 Checker              | 29, 28.9 standards check                   |
| 4.3 Assemblies           | 8, 9, 10, 15                               |
| 4.4 Standard parts       | 11                                         |
| 4.5 Formulas             | 33 (rules between values)                  |
| 4.6 Shapes               | 1, 2, 3, 4, 5, 6, 7                        |
| 4.7 Simulation           | 16, 17, 18                                 |
| 4.8 Drawings, inspection | 13, 14, 31                                 |
| 4.9 AI engineer          | 37                                         |
| 4.10 Company tools       | 27, 28                                     |
| 4.10 Packs               | 19, 20, 21, 22, 23, 24, 25, 30, 32, 34, 35 |
| 4.11 Shared base         | 12, 26, 36                                 |

Before building starts, every single row also gets its home and its test in the gap list, so none can be forgotten.

## 5. How one request runs

1. A person writes: "Two-stage gearbox, 20 hp, 1750 to 85 rpm, box no larger than 14 x 14 x 22 inch."
2. The planner writes numbered requirements in the customer's words and asks its open questions once. The person confirms.
3. Software proposes gear, shaft and bearing sizes from trusted formulas. The planner chooses and gives reasons.
4. The skeleton fixes the axes. The groups get their interfaces: input shaft, middle shaft, output shaft, housing.
5. Workers build groups from connections and shapes. The fast checks run after every edit.
6. The groups join. Full checks run: clashes, motion, assembly order, strength, requirements.
7. The critic looks at pictures and open items. Findings go back to the worker.
8. The person sees the machine, the verdict and what is still open. They approve or change something. Only affected parts
   are rebuilt and checked again.

## 6. Order

The order comes from what depends on what. Nothing is dropped.

1. Face identity, safe jobs, and the eight hard cases of section 2 as tests. Only then freeze record version 2. Then the
   evidence store, sourced materials and checker core.
2. Joints and connections, together with bolts, bearings and their formulas. This is the first full slice: one small
   machine must work from request to drawing before the tables grow. It must include a bolt through three parts, a fixed and
   a floating bearing, and an imported housing.
3. AI engineer tools for that slice, then a measured run of the five hard tests.
4. In parallel: more parts, formulas, shapes, simulation methods, drawing items.
5. Company tools and packs on the finished core.

**The slice in step 2 is the real test of this design.** We set the target score before the run. If connections do not reach
it, we find out before writing hundreds of features.

## 7. What code alone cannot solve

| Need                                       | Why                                                                   |
| ------------------------------------------ | --------------------------------------------------------------------- |
| Permission for standards tables            | DIN states that copying its data into software needs a licence        |
| A mechanical engineer                      | Someone must judge the rules, handbooks and drawings                  |
| AI test budget                             | Every gain needs repeated runs, and planners need a stronger model    |
| Approval to install and test open programs | Geometry engine version 8, a mesher, a contact solver, a beam library |
| Licence review                             | Some solvers have rules for copies on a customer's own server         |
| Real company designs                       | Clean test shapes are easier than real files                          |

## 8. What was tested on 25 December 2026

Small prototypes on one computer, not product code.

| Question                                  | Result                                                                                                                                                                                                                                                                                         |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Role names ("top of boss A") as identity? | **Rejected.** 0 wrong on one simple plate, but the reviewer broke it: with two bosses of equal height, "top of A" silently became the top of B. On an imported part only 2 of 403 faces had a unique name                                                                                      |
| Engine history as identity?               | **Works.** 1,730 checks on random plates with copies, equal heights and features cut away: 0 wrong, 0 lost. Imported parts: 4,964 of 5,179 checked faces right, 0 wrong, 215 had no usable test point                                                                                          |
| The same through fillets and hollowing?   | Fillets: 1,787 of 1,787 right and every face had an ID. Hollowing: 1,845 of 1,845 right, but 618 of 8,811 faces, all new, got no ID from the engine                                                                                                                                            |
| Own joint solver?                         | Four-bar within 3.4e-11 mm; planetary ratio exact to 9 digits; named the two rules that fight. 1,000 parts in 8.5 s, but only fixed joints, mostly to the ground                                                                                                                               |
| Weak points of that solver                | From a bad start 15 of 40 four-bars flipped. A flat parallelogram gave freedom 2; the true answer is 1                                                                                                                                                                                         |
| Checker that does not know the task?      | Found the known faults in three failed designs, in 36 to 70 s. On the planetary it also called sun, ring and planets separate, because gears with clearance do not touch: it needs connections to judge that. 42 of 491 pairs were not reached. False alarms on good designs were not measured |
| Faster rebuilds?                          | 6.7 to 2.9 s, same volume                                                                                                                                                                                                                                                                      |

**Not tested:** history through lofts, drafts and geometry engine version 8; replaced supplier files; large closed
loops and flexible groups; the connection idea with a real AI; shells and contact.

### Tests of the built parts, 25 December 2026

These use the real code.

| Question                                              | Result                                                                                                                                                                                                                                  |
| ----------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Saved faces after random edits                        | 10 features 459 checks, 45 features 249, 100 features 183, 200 features 1,078: 0 wrong, 0 falsely lost. The old engine: 26 wrong and 60 falsely lost in 750                                                                             |
| Items added, removed and moved in lists               | 9,121 right, 365 truly gone, 0 wrong, 0 falsely lost                                                                                                                                                                                    |
| Imported parts, later cut                             | 270 right, 5 truly gone, 0 wrong                                                                                                                                                                                                        |
| All 40 saved versions, old and new engine             | 37 the same. In two, the AI had pointed beside the face: 19, 125 and 300 mm away. The old engine took the nearest face without a word, once for a load; the new one refuses. The last is a broken solid that both accepted; now refused |
| Machine lost at 200 random moments (stand-in machine) | No step lost, nothing saved twice                                                                                                                                                                                                       |
| Real CAD program killed 7 times during work           | Every job finished, all with the same volume                                                                                                                                                                                            |
| One job of 335 seconds on a private server            | Finished; the old limit was 300                                                                                                                                                                                                         |
| Speed                                                 | 51 features 6.8 to 3.2 s; 101 features 2.4 times faster; same volume. Large parts are still slow: every step measures the whole solid                                                                                                   |

Tests of the parts added after that:

| Question                                      | Result                                                                                                                                                    |
| --------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Saved faces and edges after random edits      | 648 checks: 628 right, 20 truly gone, 0 wrong                                                                                                             |
| The same on hollow housings                   | 1,064 checks: 1,026 right, 38 truly gone, 0 wrong                                                                                                         |
| 39 saved versions with the new proof          | 38 as before. The welded frame is refused: its loose tubes run into each other, so their shared volume was counted twice                                  |
| A part with 200 items on a new, empty machine | 60 s without the saved steps; 9.5 s after an edit near the end with them. The file is 1.4 MB. Opened unchanged on the same machine: 0.2 s                 |
| "Worse" on four real pairs of the hard tests  | Two better versions and a fuller, unfinished gearbox open. The planetary whose gears cut into each other stays a draft                                    |
| 240 random chats with stops, drafts, failures | No working version lost, no worse version opened, no file left behind                                                                                     |
| The running application                       | 33 checks of the whole Studio, 11 of versions, Stop and the money limit, 37 of accounts, limits and payment (stand-ins for the AI model and the payments) |

The clash check now names the pairs that it did not test. Before that, an overlap that was not looked for again counted as solved.
The first full rebuild of a 200-item part still takes about a minute. Most of that is one volume and one validity check per step.

Not tested: a real loss of a hosted machine, shared steps on hosted machines, and random edits with drafted walls.

A lesson: the engine's own "valid" is not enough. It repaired a crossing outline to a "valid" solid of 1,500 mm³ where the shape
covers 2,500. So a repaired shape must also not cut through itself.

## 9. Main risks

| Risk                                             | Answer                                                                      |
| ------------------------------------------------ | --------------------------------------------------------------------------- |
| Connections do not fit unusual machines          | Custom connections, honest "not checked"; measure how often they are needed |
| The checker blocks good designs                  | Count false alarms; a person can accept a finding, with name and reason     |
| The checker itself is wrong                      | Planted faults, a second method for critical numbers, published error list  |
| The record grows too complex for the AI          | Workers see one group; errors show the right form; measure failed edits     |
| The geometry engine fails on fillets and offsets | Proof after each step; try version 8; own repair for the worst cases        |
| Code grows faster than proof                     | No feature without its tests. The tests decide the speed, not the writing   |

## 10. What the independent review changed

| Fault in the first version                                              | Now                                                                   |
| ----------------------------------------------------------------------- | --------------------------------------------------------------------- |
| Names by role could silently point at the wrong face                    | Engine history is the identity                                        |
| A connection had only two sides and no place along the axis             | Members, stations, patterns, groups, stages                           |
| Press fits were expected to overlap in the model                        | Nominal size; fit is data; free and installed shapes                  |
| The AI could type loads, material strength, or call a clash a press fit | Assumptions never pass; sourced materials; connection must pass first |
| Shape and connections depended on each other in a circle                | One fixed order                                                       |
| Evidence did not know its neighbours                                    | Full dependency key; value and verdict apart                          |
| Parallel AI workers had no rules                                        | Owners, proposals, merge step                                         |
| Files, materials, units, size and backup had no home                    | Part 4.11 and the map in 4.12                                         |
| Weak or unreachable targets                                             | Hidden faults, more runs, targets set beforehand                      |
| Bad test results were left out                                          | Section 8 shows them                                                  |
