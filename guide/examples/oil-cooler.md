# Example: counterflow double-pipe oil cooler

**What it is.** Hot engine oil flows inside a copper tube and water flows the opposite way in
the annulus around it. The copper wall is an axisymmetric solid (x is the radius, y the axis)
and each liquid is a one-dimensional stream. The tube ends are insulated, and the outer shell
is taken as adiabatic and is not meshed.

**What it shows.** Two streams coupled through a solid wall, film coefficients from duct
correlations, a comparison with the effectiveness-NTU method, and a transient start-up.

!!! warning "Illustrative inputs"
    The shell diameter (20.0 mm), the tube length (2.0 m), the flow rates and the inlet
    temperatures are assumptions made for the example. It does not represent a particular
    cooler.

The script, its results and two models are in the repository folder
[`examples/oil_cooler`](https://github.com/dilleyrd/thermal-fea/tree/main/examples/oil_cooler).
Its README also gives the steps to build the model in the desktop window.

## The model

| Item | Value |
|---|---|
| Tube (ASTM B88 Type K, 3/8 in) | 12.70 mm outside, 10.21 mm inside, wall 1.245 mm |
| Copper | k = 401 W/(m K), density 8933 kg/m³, cp = 385 J/(kg K) |
| Oil (library "Engine Oil (Unused)") | 0.002 kg/s, inlet 350 K |
| Water | 0.003 kg/s, inlet 290 K |
| Water passage | annulus, diameter ratio 0.635 |
| Mesh | 200 elements along, 4 across, 200 stream cells |

## Steady results

| Quantity | Oil | Water |
|---|---|---|
| Reynolds number | 3.9 | 120 |
| Film coefficient [W/(m² K)] | 50.2 | 452 |
| Inlet → outlet [K] | 350.00 → 321.78 | 290.00 → 299.52 |
| Pressure drop | 1.12 kPa | 18.7 Pa |

The heat transferred is 119.5 W. The duties of the two streams agree, and the relative error
of the energy balance is 2e-11. The oil film controls the resistance: the copper is 3 to 4 K
above the water and 30 to 47 K below the oil, and the drop across the copper is under 0.1 K.
The effectiveness is 0.466 in counterflow, against 0.450 for parallel flow.

## Check against effectiveness-NTU

With constant film coefficients (oil 49.47, water 446.4 W/(m² K)) the hand calculation gives
UA = 2.914 W/K, capacity rates of 4.236 W/K (oil) and 12.560 W/K (water), a capacity ratio of
0.3373, NTU = 0.6878, effectiveness 0.4656 and a heat rate of 118.35 W. The outlets are
322.06 K (oil) and 299.42 K (water). The program agrees within 0.005 K and 0.015 % with 50
to 400 elements along the tube (with 50 elements, 0.0046 K and 0.017 %).

## Start-up

Starting from a steady solution, the oil inlet rises from 350 K to 370 K over 1 s and the run
continues to 120 s. The heat transferred goes from 119.5 W to 159.9 W, and the outlets come
within 0.001 K of the new steady values (oil 333.76 K, water 302.73 K). The heat released
minus the heat gained over the run, 804.7 J, matches the rise of the energy stored in the
copper, 803.4 J. The time constant is about 20 s.

## What is simplified

- The duct correlations assume fully developed flow. The entrance region is not modeled, so
  the heat transferred is under-predicted.
- The streams are quasi-steady: the transit delay (about 70 s for the oil, 125 s for the
  water) is not represented.
- The solid properties are constant, at 300 K.
- The annulus correlation assumes an insulated outer wall.
- Each stream has one specific heat, taken at its inlet.

## Running the example

From the repository folder:

```powershell
.\.venv\Scripts\python.exe examples\oil_cooler\oil_cooler.py
```

The script builds and solves the model and writes `results.txt`, the figures and the two
`.tfea` files.
