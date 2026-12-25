# Hard tests

Five hard, published engineering problems from five industries, each with one hard change. They show what level the product can
solve today, and whether a new version is better or worse. The requests, the sources and ten fixed checks per problem are in
[`fixtures/hard-tests.json`](../fixtures/hard-tests.json). The checks were written before the first run. Do not change them to fit a result.

## Run it again

```
node scripts/local/try-model.mjs --set=hard
python scripts/local/hard_checks.py parts .forma-local/hard-cycloid-new.step
python scripts/local/hard_checks.py cycloid .forma-local/hard-cycloid-new.step --pins 11 --torque 120
```

The first command asks the connected AI model and saves a STEP file of every version. The checker uses its own formulas and never the
numbers of the app; `hard_checks.py self` compares those formulas with published answers. A person still gives the final score.

## Result of 2026-12-24

Live site, model `deepseek/deepseek-v4.1-flash-1214`, all five at the same time. "Finished" is the score after one more message that only asked
to finish everything in the request. Total cost of the AI: $0.60.

| Problem                               | First answer | Finished                  | Change                            | Time (first + finish)          |
| ------------------------------------- | ------------ | ------------------------- | --------------------------------- | ------------------------------ |
| Cycloid drive for a robot joint, 10:1 | 6 of 10      | 7 of 10 (with the change) | 15:1 geometry exact, stress wrong | 12 + 10 min                    |
| Heat exchanger with 318 tubes         | 4 of 10      | 3 of 10                   | Shell right, tubesheet too thin   | 21 + 12 min                    |
| Off-road space frame                  | 6 of 10      | 6 of 10                   | Not asked: never finished         | 32 + 24 min, both crashed      |
| Helicopter planetary stage            | 5 of 10      | 4 of 10                   | Not asked: never finished         | 32 + 28 min, both crashed      |
| Two-stage gearbox, 20 hp              | 1 of 10      | 4 of 10                   | Not asked: never finished         | 30 + 27 min, both out of steps |
| **Together**                          | **22 of 50** | **24 of 50**              |                                   |                                |

No problem passed completely.

### Right

- Cycloid: 11 pins, 10 lobes, two discs at 180 degrees, exact curve, gap 0.045 to 0.047 mm over a full turn. After the change 16 pins and 15 lobes, just as exact.
- Heat exchanger: 318 real tubes in 318 matching holes. Shell and channel walls equal to the independent ASME values, before and after the change.
- Planetary: 30/40/110 teeth, 347.6 rpm, can be assembled, meshes without overlap in the first version, inside the envelope.
- Gearbox: teeth, torques and tooth safety (1.62, independent 1.67) are right.

### Wrong

- Cycloid: pin contact stress reported as 77 MPa, really about 1200 MPa. Output pins sit in a flange without holes, marked as an intended fit.
- Heat exchanger: the tubesheet formula leaves out the holes. It asks for 44.4 mm where about 62 mm is needed. The reply says 14 baffles are in the model; there are none.
  Heads, nozzles, flanges and saddles were never built.
- Frame: 1180 MPa in the bump case, later 945 MPa; the limit is 246.7. No simulation finished. The second version is 63 loose tubes.
- Planetary: screws 7 mm beside their holes. The second version is worse than the first: two planets cut into the sun and the ring.
- Gearbox: housing larger than allowed, a gear and a shaft cut into it, keys, screws and bearing life missing.

### Limits of the product, not of the AI model

1. The CAD machine lives 30 minutes (`execution.py`, `lifetime=1800`). When it ends during a rebuild, the job stops with "internal error". Four of the 12 runs ended this way.
   A person who works on one project for half an hour can meet it too.
2. An AI answer may be 16,000 tokens long (`studio/spend.py`, `MOST`). 46 of 250 answers were cut off, 24 of them in the gearbox.
3. There is no feature for tube frames. Joining 35 tubes one after the other takes more than 240 seconds, the limit.
   Joining all outsides at once takes 5 seconds, but with the bores cut the result is 45 pieces that cut through each other. The first
   saved frame is also a broken solid: its volume reads 6.34, 6.56 or 6.57 million mm³. Tubes must stay separate bodies with fitted ends.
4. A design is saved although the clash check did not finish, a check failed, or it is worse than the version before.
5. The AI can mark any overlap as intended, so it can switch off the clash check that should judge it.
6. The AI writes its own formulas. Nothing compares them with a trusted one, so a wrong formula gives a green check.

These were the limits on the day of the test. Since then points 1, 2 and 4 are solved in the code, and point 5 is shown to the person as
a note beside the version. Points 3 and 6 are open. The five tests have not been repeated yet.

The load points of the frame and the material values of the gears are our own choice where the source gives none.
