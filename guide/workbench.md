# The browser Workbench

The Workbench is a second way to use ThermalFEA: a page in your web browser, served by a
program on your own computer. It solves the same two-dimensional conduction models as the
desktop window, with the same solver, and reads and writes the same model files.

This page is for a thermal engineer who has not opened it before. Everything here works
without the assistant and without a network connection.

## Start it

Install the program first ([Installation](installation.md)). Then, in PowerShell, from the
repository folder:

```powershell
.\scripts\workbench.ps1
```

The script serves the page at `http://127.0.0.1:8765/study.html` and opens it. Only your own
computer can reach that address. Press Ctrl+C in PowerShell to stop.

| Parameter | What it does |
|---|---|
| `-Port 8766` | Use another port, for example when 8765 is taken |
| `-NoOpen` | Do not open the browser |
| `-StudiesRoot FOLDER` | Keep your studies in another folder |
| `-Model FILE.tfea` | Show a model in the read-only viewer |
| `-Study FOLDER.tfstudy` | Show a study folder in the read-only viewer |
| `-Live` | Use a language model through OpenRouter, see [The assistant](#the-assistant-optional) |
| `-LiveBudget FOLDER` | With `-Live`: enforce the ceiling of a budget folder |

A **study** is your model together with its saved versions and results. Studies are kept in
`%APPDATA%\ThermalFEA\workbench-studies`, or in the folder named by the environment variable
`THERMALFEA_STUDIES_ROOT`. The **Studies** button (Ctrl+O) lists them,
last opened first. To make one, type a
**Title** there and choose **New study**.

## The five stages

Three words matter:

- The **draft** is the model you are editing. It is kept, but it cannot be solved.
- A **saved revision** (Rev1, Rev2, …) is a fixed copy of the model that you have approved.
  **Rev0** is the study before the first save: there is no approved model yet. In the guide,
  RevN stands for any number.
- A **run** is one solution of one saved revision.

`Rev` and a number always mean a revision. A name such as r0 or r2 that you give to a radius or an
object stays as you wrote it: "Rev2 · Rim radius r0 = 5 mm". Studies from earlier versions open
unchanged and show the new wording.

Saving never solves anything. The page says so after each save: "Saved RevN. No analysis was
started."

The numbered buttons at the top change only what you are looking at. Choosing a stage never
saves, starts or discards anything.

| Stage | What you do there | What can change |
|---|---|---|
| **1 Define** | Geometry, materials, loads, mesh settings | The draft |
| **2 Inspect** | Mesh the saved revision, or preview the draft's mesh | Nothing stored |
| **3 Review** | Compare the draft with the last saved revision | **Approve and save RevN** |
| **4 Solve** | Run a saved revision | A new run and its results |
| **5 Evaluate** | Read the results of runs | Named plots; the model stays |

A study is edited from one browser tab at a time; another tab offers
**Transfer editing to this tab?**. If you leave with unsaved work, the draft is offered again
next time, with **Continue this work** and **Discard it**.

## A first model

Two plates, each 50 mm x 40 mm and 10 mm deep, k = 50 W/(m K), joined by a thermal contact
of 1,000 W/(m² K). The left edge is at 400 K and the right edge at 300 K. New studies use
millimeters.

1. Open **Studies**, type a title and choose **New study**.
2. Choose **Create geometry**. Feature **Rectangle**: **Lower-left x** 0, **Lower-left y** 0,
   **Width** 50, **Height** 40, **Feature name** left. Choose **Create geometry feature**.
3. Press **+** beside **Geometry** in the Model Explorer and make a second rectangle with
   **Lower-left x** 50, named right.
4. Press **+** beside **Materials**. Set **Source** to **Custom values**, **Name** Solid,
   **Conductivity** 50, then **Create material**.
5. Press **+** beside **Parts**. **Name** Left part; under **Surfaces** choose
   **Pick in drawing**, click the left plate, **Finish**; **Material (model or library)**
   Solid; **Thickness** 10; **Create part**. Do the same for Right part.
6. Press **+** beside **Loads and boundary conditions**. Choose **Fixed Temperature**, pick
   the left edge with **Pick in drawing**, **Finish**, **Temperature** 400, **Create load**.
   Repeat on the right edge with 300.
7. Press **+** beside **Contacts**. Pick the middle edge under **Shared boundaries**, set
   **Conductance** 1000, then **Create contact**.
8. Under **Mesh** in the Explorer select **Target size**, type 5 in **Global element size** and
   press Enter.
9. Choose **Review changes**, read the list, then **Approve and save Rev1**.
10. Choose **4 Solve**, then **Run Rev1**. Wait for "Rev1 solved".
11. Choose **5 Evaluate** and open the **Heat and energy** tab.

**Reactions and heat flows** shows 13.3333 W: positive where heat enters the body, negative
where it leaves. In **Contacts**, the side mean temperatures are 366.667 K and 333.333 K. The
**Checks** tab compares the run with the textbook result for slabs in series, also 13.3333 W.

By hand: each plate has a resistance of L/(kA) = 0.05/(50 x 0.0004) = 2.5 K/W and the contact
1/(1000 x 0.0004) = 2.5 K/W, so q = 100/7.5 = 13.33 W.

### Add a hole and refine the mesh

1. In **1 Define**, press **+** beside **Geometry**, choose **Cut a circular hole**, set
   **Feature to cut** to left, **Center x** 43, **Center y** 20, **Radius** 5, and choose
   **Create geometry feature**. Review, save Rev2 and run it. This is the effect of the hole.
2. Press **+** beside **Rules** under **Mesh**. Choose **Part element size**, pick the left
   plate as **Target**, set **Element size** 2, **Create mesh rule**.
3. Add a **Distance refinement**: **Target kind** **Boundaries**, pick the hole rim under
   **Refine near**, **Smallest size** 0.25, **Largest size** 2, **Inner distance** 0.5,
   **Outer distance** 8. Save Rev3 and run it.
4. Edit that rule, set **Smallest size** to 0.125, then save Rev4 and run it.

| Run | Model and mesh | Heat rate [W] |
|---|---|---|
| Rev1 | No hole, 5 mm | 13.33333 |
| Rev2 | Hole, 5 mm | 13.03617 |
| Rev3 | Hole, left plate 2 mm, rim 0.25 mm | 12.94678 |
| Rev4 | Hole, left plate 2 mm, rim 0.125 mm | 12.94638 |

Read these numbers with care:

- **Rev1** has an exact answer, 13.33333 W.
- **Rev2** draws the hole with only seven nodes on its rim. Its heat rate holds the effect of the
  hole and the error of that coarse outline together.
- **Rev3** changes two things: the outline of the hole and the element size of the left plate. Its
  -0.089 W is not a pure mesh effect of either one.
- **Rev4** changes only the rim size. The heat rate moves by -0.0004 W (-0.003 %), so the total heat
  is not sensitive to this last step.

That last step is a sensitivity, not an error bound. It says nothing about peak flux at the hole.
Before you call a mesh good enough, set the accuracy you need and compare with a reference that
does not come from this program. The last digits depend on the mesher; do not expect them to
agree exactly on another installation. To compare two runs side by side, pick them as
**Baseline** and **Comparison** in Evaluate and open the **Compare** tab.

The mean temperatures of the two contact sides differ by 33.333 K in Rev1 and about 32.37 K in Rev4.
These are area weighted means. With a hole the local difference varies along the joint.

## Finding your way around

**Model Explorer** (left) lists the model: **Geometry**, **Selections**, **Parts**,
**Materials**, **Loads and boundary conditions**, **Contacts**, **Flow**, **Mesh**,
**Analysis** and **Results**. Each row has an icon for the type of the object, its name and one
value, for example "Left edge · 400 K". The icon follows the type, also after you rename the
object. The arrow keys move through the rows and Enter selects. **+** adds an object; the **⋯**
menu renames, copies, removes or suppresses one. F2 renames and Delete removes.

**Selection** (below it) shows the full name and a short description of the chosen object, or what
you clicked in the drawing, with links to the objects that use it. **Properties** (right) edits the chosen object. A typed value takes effect when
you press Enter or leave the field; until then it is marked as pending.

In the drawing, the wheel zooms at the pointer, a middle-button drag or Space-drag pans, and
F or 0 fits. While picking, Enter finishes and Esc cancels. **View** switches panes, colors,
labels, condition symbols and a stretched view for thin parts.

### Reading the drawing

| Mark | Meaning |
|---|---|
| Thermometer and thick edge | Prescribed temperature. With two or more different values the higher is warm and the lower cool; equal values look alike |
| Short strokes behind an edge | Insulated |
| Arrows with a signed value | Prescribed heat flux [W/m²]; positive heats the body |
| Lines on both sides of an edge | Thermal contact |

The legend names the marks in use. A temperature mark says nothing about the direction of heat.
**Values** and **Conditions** above the drawing switch the text and the marks. When there is no
room, some labels are left out and the drawing says how many; zoom in or select the object to read
them. If several conditions lie on the same edge, a click asks which one you mean.

A condition whose edge no longer exists reads **Missing target** and is not applied. Its value is
kept. Select it and choose the new edge yourself; the program does not pick one for you.

A **selection** is a set of edges, points or surfaces. It is defined by picking or by a rule.
Properties says which, states the rule in words and gives the current matches. The words name
the parts and features a rule is limited to. In an axisymmetric model a radius reads as R, the
distance from the axis. If the words cannot say everything, Properties says that the description
is partial and offers the complete stored rule. Review lists the new and changed selections in
the same words.
**Technical details** shows the stored form.

Drag the bars between panes to resize them; a double-click restores the default width.
**Reset layout** puts everything back.

**Undo** and **Redo** (Ctrl+Z, Ctrl+Y) work on the draft. To go back to a saved revision,
select it under **History** and choose **Restore as new draft**.

Units are display only: values are stored in SI with temperatures in kelvin. Change them
under **Tools** > **Display units**, or in the unit box beside a field. Changing units does
not make a run out of date.

## Define the model

**Geometry.** Add a **Rectangle**, **Circle**, **Polygon**, **Point**, **Line**, **Arc**,
**Spline** or **Surface from curves**, then combine or move shapes. Earlier steps stay
editable. **Place in drawing** with **Snap** enters points by clicking.

**CAD import.** In **Studies** choose **Import CAD into this study** for a STEP, BREP or DXF
file. The preview shows the unit the file declares and proposes a scale. Check it, then
choose **Import into the model**. The geometry must lie in the z = 0 plane.

**Materials.** **Tools** > **Materials** shows built-in solids, your own library and fluids.
**Copy into model** takes a solid into the study. A property can be a constant, a table
against temperature or an expression. A planar part also needs a thickness.

**Loads.** The load types are **Fixed Temperature**, **Heat Flux**, **Heat Flow**, **Heat
Generation**, **Heat Power**, **Convection**, **Correlation Convection**, **Radiation to
Ambient**, **Symmetry** and **Adiabatic**. An edge with no load is insulated.

**Contacts.** Without a contact, touching parts are perfectly joined. A contact puts a
conductance across their shared boundary.

**Streams and networks.** Under **Flow**, a stream is a one-dimensional fluid that exchanges
heat with the walls you choose. It needs a fluid, a cross-section, an inlet temperature and
either a mass flow or a network that supplies it. A network has nodes (fixed pressure or
external inflow) and branches. This is not CFD. Streams along a path in the plane or through
the plane are available; through-plane streams are refused in axisymmetric models.

**Heat-transfer coefficient.** **Tools** > **Heat-transfer coefficient**: choose a
**Correlation**, read its **Validity**, enter the values and press **Calculate h**. You get h,
Nu, Re, Ra and the regime. To use the result, pick a **Boundary selection** (name one first)
and press **Add this load**. "Convection with fixed h" keeps the number; "Correlation load"
lets h follow the wall temperature. See [Correlations](correlations.md).

### Load groups

Select **Loads and boundary conditions**. Under **Load groups** choose **New load group**, give a
name and tick existing loads. The group then offers **Suppress all**, **Activate all** and
**Delete the … member loads** in one step.

- Naming, changing or dissolving (**Ungroup, keep loads**) a group changes no load, revision or result.
- Suppressing, activating or removing the loads is a model change: Review lists every load, and
  Undo takes the step back.
- The assistant may propose the same step, for exactly the present members of a group. It cannot
  name a group.
- Groups travel with a copy and with a portable study. A `.tfea` file cannot carry them.

## Mesh

The mesh settings hold the **Global element size**, the **Element order** (linear or
quadratic) and the **Element shape** (triangles or quad-dominant quadrilaterals). Under
**Rules** you can add a part element size, a boundary or point element size, boundary
divisions, structured parts and distance refinement. Where parts share an edge, the finer
size applies. Structured parts need three or four sides and no holes.

In **2 Inspect**, **Generate mesh** meshes the saved revision. With unsaved changes,
**Preview mesh of draft** shows what the draft would give. Both are for looking: a run makes
its own mesh from the saved model. The mesh panel gives element and node counts, element
sizes per part, what each controlled boundary received and shape measures, and can locate a
poor element. Good shapes do not show that the solution is accurate; compare refined runs.

## Run

The **Analysis** node sets the **Geometry type** (planar, or axisymmetric with x the radius
and y the axis), steady or transient, and the tolerances. A transient also has an **End
time**, time step settings and a choice of which steps to store. **Initial state** sets the
starting temperature.

In **4 Solve** choose **Run RevN**. You see the step, time, iterations and residual. The job
keeps running if you close the page. A solution that does not converge is not accepted.

**Cancel job** stops a run. The steps already stored can be viewed with
**View stored steps**, but they are not a finished solution.

For a transient, **Start from** can continue from the end of an earlier run, or from the last
stored step of a cancelled one. The earlier run is not changed. A continuation is refused if
the mesh has changed.

**Limits of local solving** shows what a study may use, what it has used and what is left. A new
study allows 12 solve attempts, 30 minutes in all and 10 minutes per job. The next job may take the
smaller of the time per job and the study time that is left. To allow more, or less:

1. Choose **Change limits** and enter the new values. The highest are 1,000 attempts, 30 days in
   all and 7 days per job.
2. Choose **Set limits**. The run is described again under the new limits. Nothing starts.
3. Choose **Run RevN** as usual.

Attempts and time already used stay used; a job that was stopped at its time limit counts too. A
limit does not lift a stop that was set for the study elsewhere. The assistant cannot change
limits. The history of the study keeps the old and the new values.

**Run it from the command line instead** is optional. It closes the study and gives you the
command.

## Results

**5 Evaluate** reads stored results. Choose the run under **Baseline** or **Run**. Transient
runs have playback controls and **Go to time**.

| Tab | What it shows |
|---|---|
| **Contour** | Temperature, heat flux or gradient; color range, levels, colormap, arrows |
| **Cases** | The peak of each part against your limit, for the runs you name as design cases |
| **Probes** | Values at a typed point, a clicked point or a node |
| **Paths** | Values along two points, a polyline or a boundary selection |
| **Histories** | A quantity against time |
| **Heat and energy** | Reactions, heat flows, contacts, films, energy balance |
| **Flow** | Stream and network results |
| **Checks** | Run checks and a textbook reference where one applies |
| **Convergence** | Nonlinear iterations |
| **Mesh** | The mesh this run used |
| **Compare** | Comparison minus baseline, and what differs between the two models |
| **Export** | Files and the report |

The drawing names what you see: quantity, run, whether it is historical, its role and its size, for
example "Temperature · Rev3 · Historical · Baseline · 100 × 40 mm". The Explorer keeps showing the
current model, which can have another size. A probe belongs to the run named beside it. A point
outside that run's geometry has no value.

**Color display** in Contour is **Banded** or **Continuous**. It changes the colors only. Measured
values, the scale, minimum and maximum stay the same. Exported images use the viridis colors,
whatever you see on the page.

If the stored files of a run no longer verify, its plots are removed and the page names the run and
the reason. Put the original file back and read the run again to use it.

In **Contour**, "smooth nodal" values are averaged for display; "per element" shows what each
element gives. Keep a view as a named plot with **Save plot**.

The **Export** tab writes a nodal CSV, a VTU file for ParaView, contour and arrow images, a
chart image or CSV, an animation (GIF, or MP4 if ffmpeg is installed), a text summary and,
with **HTML report**, a self-contained report of the shown step.

If you save a new revision, the earlier results stay available and the page says that the
model has changed since the run.

### Limits and design cases

**Cases** answers the question "which part gets too hot, and which change helps?".

1. Show a run. Open **Highest temperature allowed**, choose the unit first, type a limit for each part
   that has one, and say where the limit comes from. Choose **Keep limits**.
2. Under **Name the shown run** type a name, for example "Degraded contact", and choose the case it is
   compared with. Choose **Name this case**.
3. Change one input, save, run, and name the new run in the same way.

The table has one row for each case: the inputs that differ, the peak and the margin of each part, and the
part with the smallest margin. Margin = limit minus peak. "within" and "over" come from the exact numbers,
not from the rounded ones. A peak exactly at the limit is within it. Choose a name to see that case on the
drawing with the peak of each part. All cases then share one color scale (**Range: common to the design
cases** in Contour).

- A peak is the highest nodal temperature on the elements of that part. A node on a bonded interface
  belongs to both parts. If several places are equally hot, the page says so and marks one of them.
- If a part has no value, the case is not called passed, and the reason is given.
- If you change a limit, every case is judged again under a new version. The earlier verdicts stay below
  the table and in the decision history with the limit they used.
- A case that differs from its reference only in the mesh is listed under **Mesh sensitivity**. If the
  verdict would change with the mesh, it is called unresolved. A small change is no error bound.
- A transient run gets no verdict, because its last step does not show the highest temperature in time.
- Limits and names change the study plan only. They save no revision, start nothing and give the
  assistant no access.

**Summary** saves the question, the cases, the checks and the runs as a Markdown file. **Case file** saves
the same as JSON. A portable study archive does not contain limits and cases. In a copy of the study choose
**Load a case file into this copy**: it takes over the names and limits, checks that each run has the same
results, and reads every value again.

## Files

Open **Studies**, then **New from an example or file**.

- Start blank (planar or axisymmetric), from a plate or from a verification example. An
  example opens as your own copy.
- Import a `.tfea` model, a `.tfea.h5` results file, a portable `.zip`, or a STEP, BREP or
  DXF file. You can inspect read-only or open an editable copy. Your source file is not
  changed. An editable copy of a results file takes the model, not the results.
- **Save a copy** makes a second study.
- **Variants** keep alternative drafts side by side; nothing is solved until you save and run.

**Export** in the Studies dialog gives:

| Choice | Use |
|---|---|
| **Native model (.tfea)** | Open in the desktop program or use from the command line |
| **Schema-1 compatible model** | For an older reader; refused if physics would be lost |
| **Portable study archive (.zip)** | Move revisions, and results if you choose, to another computer |

A `.tfea` file is one model. It carries no saved revisions, runs or results. The export lists
what is left out; read that list before you rely on the file. If a file the model reads is
missing, the page names it; press **Choose the file…** to supply it again.

## The assistant (optional)

The assistant tab takes typed requests. With `scripts\workbench.ps1` it is an **offline
scripted assistant**: it answers a set of fixed phrases with prepared replies computed on
your computer, and nothing leaves it. It is not a language model.

- **What it can see.** Without permission it cannot see your study. It can still propose
  changes, look up materials, convert units and calculate film coefficients.
- **Permission.** Share what it asks for under **Share study data** with **Allow and start
  session**, or answer a request with **Allow once**, **Allow within RevN** (until you save the
  next revision) or **Decline**. **Revoke** ends a permission; so does saving.
- **Proposals.** Changes appear as "Proposed changes, not used yet". Choose **Use in my
  draft** or **Keep my draft**.
- **Who decides.** The assistant never saves, approves, starts or cancels a run. You press
  **Approve and save** and **Run**.

**Agent Inspector** shows what the assistant was allowed to do, which tools it called, and the
[history of decisions](#engineering-decision-history).

### Use a live model

The script starts offline. For a live model, set `OPENROUTER_API_KEY` in the PowerShell window and
start with `-Live`:

```powershell
.\scripts\workbench.ps1 -Live
```

The button in the header shows the mode: **Offline**, **Assistant off** or **Live** with the model.
It opens **Assistant connection**:

- **Saved profiles** and **New profile** choose the model and its limits.
- **Consent** and **May send** say what is shared now. The page asks **Send to a remote assistant?**
  before the first message. If you cancel, nothing is sent and your words stay in the box.
- **Cost** is what the provider reported. Without a budget folder no spending limit is enforced, and
  the provider may charge you.
- A profile limits the model calls and tool calls of one question. If a limit ends a question, the
  reply says so. Ask for a smaller part, or use a profile with higher limits.
- Saving, or another permission, starts a new session. The assistant does not remember the earlier
  messages. Share the study plan, or repeat what it needs.
- **Stop sharing** ends the permission. **Return to offline** also turns the profile off.

With `-LiveBudget` the server refuses a call that could pass the ceiling. A call without a clear
reply stays counted at its highest possible cost. Create a budget folder with
`python -m thermalfea.study.workbench_spend create --help`.

### Study objective and next step

The card **Study objective** at the top of the assistant tab keeps the question of the study. Choose
**Write** or **Edit** and fill in what helps: engineering question, quantity of interest, decision
criterion, assumptions, next step, decision needed. The card also works without the assistant.

- The plan is stored with the study on your computer. It stays after a save, a new session and a
  restart. Changing it makes no revision, approval or run.
- The assistant can suggest entries. They are marked as its words. Choose **Use in the plan** for
  the ones you want, or **Dismiss**.
- **Keep in the study plan**, in Evaluate, stores a verified heat rate or comparison with its
  revisions and runs. If only one run has the reading, the other side says "not available" and there
  is no difference.
- The heat rates of two runs get a difference only if the load covers the same boundary segments in
  both. Otherwise you see both values and the reason.
- A comparison that an earlier version of the program stored shows both readings without a change and is
  not sent. To check it choose **Open in Evaluate**, then **Compare**, and keep the load again.
- If the stored results of a run no longer pass verification, its kept reading stays on your computer
  with a warning. It is not sent. If those results were shared, that permission ends.
- Limits and design cases stand below the objective. The assistant gets a limit only with the study plan,
  and the name of a case only if its run is shared too.
- If the model or the question changed after an entry was written, the card asks you to check it.
  Choose **Still valid** or edit it.

**Context for next request** shows what the next message would carry: the study and runs, the text of
the plan, and what stays on your computer with the reason. The plan is sent only if you tick **Send
the study plan** under **Share study data**. An entry that may repeat a result is held back until the
runs it came from are shared too.

After a save the page says "Saved Rev3. Your plan is here. Choose what to share for the next
request." The permission has ended; the plan has not.

While the assistant works, **Stop and end access** ends the permission and stops further steps. A
message that was already sent cannot be called back.

### Engineering Decision History

Open **Agent Inspector**. The history lists, in order, your requests, the original replies, the checks
of ThermalFEA, your decisions, and the runs with their verified results. Choose an entry to see its
values and where each came from:

| Source | Meaning |
|---|---|
| Engineer supplied | Found in your words or entered by you |
| Assistant proposed, assistant derived | Chosen or worked out by the assistant. A proposal shows only that it was proposed |
| Application converted | Changed by ThermalFEA, for example mm to m |
| Verified from run | Read from the stored files of a checked run |
| Engineer changed | You changed the proposed value |
| Unknown | The records do not say |

- Filter by revision, run or object. **Decision history** beside a selected object, a revision and a
  result opens the matching part. **Include where it came from** adds the earlier steps.
- A refused proposal keeps every field as it was received, with the reason.
- **Show every call and check** adds the routine steps.
- **Export JSON** and **Export Markdown** save the entries shown, without paths and credentials. They
  do hold your questions and the replies, so read them before you pass them on.

"Engineer" is the person at this Workbench; ThermalFEA does not check who that is. For a test, set the
environment variable `THERMALFEA_OPERATOR` before the start, for example to `Test operator`; the
history then shows that name.

The plan and the assistant log stay in the study folder. **Portable study archive**, **Save a copy** and
`.tfea` files do not contain them. To pass on the reasoning, export the history as well.

## Limits you will notice

- Two dimensions only: planar or axisymmetric. No CFD and no structural coupling.
- Enclosure radiation and phase change are not available; such a model is refused.
- The page works only on the computer that runs it.
- One editing tab per study; the solve limits of a new study can be changed in Solve.
- Uploads are limited: 10 MB for a `.tfea` file, 50 MB for CAD files, 64 MB at most.
- Inspection meshes and assistant permissions do not survive a restart of the server.
- MP4 animation needs ffmpeg.

[Limitations](limitations.md) lists the limits of the solver itself.
