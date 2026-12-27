# Browser drivers for 3G

They use the helpers of [wb3c](../wb3c/README.md): the real launcher, real mouse and keyboard, real solver
jobs. No network and no key. The person at the page is recorded as "Test operator".

```
node tests/browser/wb3g/direct.mjs <repo> <output folder> <width> <height> <http port> <devtools port>
```

| File | What it does |
|---|---|
| `baseline.mjs` | The nominal study on a program without 3G. Its two failures are the gap: the page cannot name the peak of a component |
| `direct.mjs` | The study by the page's own controls: four cases, limits, common color scale, three mesh checks, a changed limit, restart, summary, trace |
| `assisted.mjs` | The same study with the offline scripted assistant: refused and corrected proposal, a direct edit of the proposal, a refused reading, a remedy, a written decision, restart, trace |
| `readback_electronics.py` | Recomputes every shown number from the stored arrays with h5py and NumPy, without ThermalFEA |
| `help_electronics.mjs` | The model as typed values and picked targets, the model card and the opening question |

`direct.mjs` and `assisted.mjs` need about two minutes each. To run a driver on another checkout set
`PYTHONPATH=<repo>/src`.

```
python tests/browser/wb3g/readback_electronics.py <study folder> <design-cases.json> <output.json>
```

The scripted assistant shows integration, numbers and permissions. It is no evidence of how a language
model reasons. No reference result of the exercise is written in these files.

## Live evaluation

It costs money and needs the owner's authorization for this purpose, model and amount. The steps are those of
[wb3f](../wb3f/README.md#live-evaluation), with a new budget folder. Ask the opening question of
`help_electronics.mjs`. Give the model card and the two contact values when asked. Do not name the two
prescribed remedies or any result before the assistant has recommended a remedy of its own.
