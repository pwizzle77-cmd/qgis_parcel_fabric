# Parcel Fabric for QGIS

Parcel Fabric is a records-driven parcel map for property appraisers and mappers.
Every line, corner, and parcel belongs to the plat, deed, or survey that created it.
When a parcel is split, merged, or rebuilt, the old feature is retired and kept.
Nothing is thrown away, so you can see what the map looked like before the change
and which document did it.

Field names follow the ArcGIS Pro parcel fabric, so a fabric can move between the
two. The plugin is independent of Esri. It is pure Python: QGIS, the Qt that
comes with QGIS, and the standard library.

The interface follows the QGIS locale. English, Dutch, French, German, Italian, Japanese,
Polish, European Portuguese, Simplified Chinese, Spanish, and Swedish are available.
These translations are machine-made.

**Version 0.10.29.** QGIS 3.40 or newer, including QGIS 4. Test a new office
database on a copy before you use it for the live roll.

## Install

From QGIS: **Plugins → Manage and Install Plugins**, search for **Parcel Fabric**,
and install it. Or install a zip:

1. Download `parcel_fabric-0.10.29.zip` from the
   [GitHub release](https://github.com/pwizzle77-cmd/qgis_parcel_fabric/releases/tag/v0.10.29),
   or run `python build_plugin.py` to make `dist/parcel_fabric-0.10.29.zip`.
2. **Plugins → Install from ZIP** and pick that file.
3. Enable **Parcel Fabric**.

The toolbar shows Records, Traverse, Build, Assign Parcel Numbers, and Check
Fabric, then the active record, Split, Merge, Post, Remove draft, and the next
step. **More** holds the rest. The same commands are in the **Parcel Fabric** menu.

| Shortcut | Tool |
| --- | --- |
| Alt+Shift+R | Records |
| Alt+Shift+T | Traverse |
| Alt+Shift+B | Build |
| Alt+Shift+N | Assign Parcel Numbers |
| Alt+Shift+C | Check Fabric |

Records and Traverse are docks. If the dock is narrow, scroll to reach the buttons.

## A normal day

The toolbar names the next step.

1. **File the record.** In Records, **New Record** stores the plat or deed: type,
   book, page, date, and the scan. You can file it before anyone draws it.
2. **Set it active.** New lines, points, and parcels are stamped with that record.
   Hand-drawn features are too.
3. **Map it.** Traverse a description, or split or merge parcels already on the map.
4. **Build**, if you drew lines and still need the polygon.
5. **Assign Parcel Numbers** when the new parcels need a roll number.
6. **Check Fabric** before you call the work done.

## Start a fabric

**More → New Fabric** creates one in a GeoPackage or in a saved database
connection (PostgreSQL/PostGIS, SQL Server, or Oracle). Pick a projected
coordinate system in feet, US survey feet or international feet, and the parcel
types (the default is `Tax, Lot`). Every type shares one `Parcels` table and one
`Parcel_Lines` table. `ParcelType` says which is which.

**More → Add Fabric to Map** opens a fabric that already exists.

Use a State Plane or another survey coordinate system. Web Mercator and
latitude/longitude are refused, because they distort bearings and distances.

**More → Fabric Settings**

- **General.** Parcel types, snap tolerance, closure ratio, and how closely a new
  traverse must fit existing lines. **Allow multi-polygon parcels** lets one
  parcel number hold several polygons. On an older GeoPackage this saves a
  backup of the file first.
- **Documents.** The folder for scans, and the folder and file names. Tokens are
  `{type}`, `{book}`, `{page}`, `{name}`, `{year}`, `{date}`, and `{id}`.
  Example: folder `{type}/Book {book}`, file `{type}_B{book}_P{page}`.
- **Parcel numbers.** How a number splits into a parent and a suffix (default
  `-`, 3 digits, parent `000`, so `12345-002` and a Florida strap both work),
  and where section, township, and range come from.
- **AI Services.** Optional. See Read Deed below.
- **Multi-user.** Database rules so a retired feature stays retired and fabric
  features cannot be deleted.
- **Maintenance.** Indexes, statistics, and space, for a database that only grows.

**More → Default Style** restyles the fabric group. Points show from 1:4,000,
lines from 1:12,000, lots from 1:24,000, and blocks from 1:50,000, and closer.
Parcels and subdivisions stay visible at every scale.

Ground to grid lives on the record: `QPF_ScaleFactor` and `QPF_Rotation`
(degrees). Traverse applies them to the shape. The line still stores the record
bearing and distance, plus `Scale` and `Rotation`.

## Records and documents

The Records dock is the list of plats, deeds, and surveys.

- **New Record** files one. Leave **Start mapping now** off if you are only
  indexing the document. **Not mapped yet** lists records that have no parcels.
- **Set Active** chooses the record that the next edit belongs to. The toolbar
  shows its name, book, and page.
- **Hold until posted** is checked on a new record, and **Recorded on** is
  today. Uncheck Hold only when that record should go straight onto the live
  map. What you draw is saved on the Unposted layers. The parcels it will
  replace stay on the live map until **Post** (also on the toolbar). **Remove
  draft** deletes selected unposted parcels. **Discard unposted** deletes that
  drawing and leaves the live map as it is. Find a record matches the name,
  book, page, parcel id, and parcel number. 12/34 finds book 12 page 34.
- **Attach** copies a scan into the document folder and names it from the record.
  **Document** opens that scan. **Edit** corrects the record. If the book or page
  changes, the file can be renamed to match.
- **Closure Report** is a printable page for that record: every course, the
  misclose, the precision, and the area from the record, from the coordinates,
  and from the stated area.
- **Remove mistake** is the one undo that really deletes. It removes what that
  record created and restores what that record retired, and only when no later
  record used the work. The scan stays in the folder. For a throwaway file,
  delete the GeoPackage.

A parcel can carry more than the one record that created it. **Parcel Documents**
holds each extra deed. Split and Merge have **Attach document** for the book,
page, and scan of the deed you are mapping. Those deeds are copied onto the new
parcels, and the parcel report lists them as other documents.

## Draw a parcel

**Traverse** is for a metes-and-bounds description.

- Pick or type the point of beginning. It snaps to fabric corners. Start X and Y
  keep every digit.
- Type a course as `N 45-30-15 E` or `S45°30'15"W`. Distances are feet unless
  you add `m`, `ch`, `rd`, `lk`, or `vr`.
- A curve takes a radius, a side (R or L), and an arc, chord, delta, or tangent
  length. Say whether the bearing is the chord, the tangent, the radial, or the
  tangent of the previous course. Curves are stored as true arcs.
- **Paste description** reads a legal description with the COGO Workbench parser
  and lets you review it before the courses fill in.
- **Import CSV** replaces the courses with a COGO Workbench course table. Use
  the header `kind,direction,distance,radius,measure,side,basis`. Choose the
  source distance units when importing, and set the point of beginning in
  Traverse.
- Misclose, ratio, and area update as you type. Compass rule adjustment is
  optional.
- **Preview** draws the lines, points, and parcel without saving. **Clear**
  drops that preview and leaves the courses.
- **Save** writes them only when the traverse is good: there is an active record,
  the misclose is inside the ratio in Fabric Settings, the ends meet within the
  snap tolerance, no courses cross, and the parcel builds. An open traverse must
  start and end on fabric points, or go to Connections.
- Where the new parcel adjoins one already mapped, corners within the fit
  distance are held to existing corners and lines. A course that runs along an
  existing line reuses it, and a neighbor's line is split at a new corner. The
  preview reports the largest adjustment. The lines keep the record bearings
  and distances.
- Course offsets are converted from the foot definition you chose into the
  fabric's map units, so a meter fabric draws at the right size. Record
  dimensions, closure, and calculated area stay in feet and square feet.
  Existing lines are not resized.

**Read Deed (AI)** is optional. It turns a deed file into those courses. Details
are below.

**Build** turns closed loops of current lines into parcels, curves included. A
seed polygon (`IsSeed = 1`) inside a loop passes its name on. Misclose and
`CalculatedArea` come from the record dimensions. The record's footprint and
parcel count update. Building again rebuilds the same loops. It does not make
a second copy. New parcels are numbered as they are built.

**Assign Parcel Numbers** writes the roll number on the parcels you select.

- A strap looks like `12-4S-16-02942-000`. That fills `Section` 12, `Township`
  4S, `Range` 16, `ParcelID` `02942-000`, `ParcelSeq` 2942, and `SplitNo` 0.
- **Next unused ID** takes the next free number in that section, township, and
  range, with split `000`.
- **Splits of a parent** writes `-001`, `-002`, and so on, from the highest split
  already used, northwest to southeast. The parent can be retired by the active
  record at the same time. A retired number is never reused.
- **Type each parcel's roll ID** stores the county's own id, up to 30 characters,
  and clears the strap parts.

Section, township, and range come from PLSS layers. Out of the box the plugin
uses the BLM National PLSS service (sections, plus townships for township and
range). Only the features at each parcel are requested. The two layers are added
to the fabric group, unchecked. In Fabric Settings you can turn that off and
pick your own sections layer and, if you need it, a township layer. If the
service cannot be reached, parcels are built without numbers and you can number
them later.

**Check Fabric** opens at once and names the check it is running. It looks for
open loops, lines without COGO, line ends without points, a poor misclose,
stated area against calculated area over 1 percent, unbuilt seeds, features
with no record, overlaps, and gaps that are wider than the snap tolerance but
still a sliver. A road-width opening is left alone. A condo or common-area unit
on its land parcel is not an overlap. A shared edge a hair apart, inside
tolerance, is not an overlap. An empty parcel, a self-crossing straight parcel,
and a repeated vertex are reported too. Double-click a row to zoom. Records
with no recorded date are listed, because Parcel History cannot place them.

## Change a parcel

These tools need an active record. What they replace is retired by that record.
The new features belong to it. They use the parcels or lines you have selected,
and the window stays open for the next edit.

**Split** (on the toolbar) cuts one selected parcel.

- **Draw Cut Line** snaps to fabric points. Right-click to finish. A click near
  the parcel's own edge lands on that edge, so you can cut a piece out of one
  side as well as straight across.
- **Use historic lines** draws the retired sides inside that parcel in blue.
  Those are the old sides of a parcel that was merged. Click the sides that
  touch. They are joined into the one cut. Click a side again to drop it.
  Right-click to stop. The rest of the county's retired lines stay hidden.
  A side that already lies on the outside line is not drawn again.
- Boundary lines the cut crosses are split. The old line is retired. Each half
  keeps its share of the record distance and points back with `ParentLineID`.
- The pieces are numbered as splits of the parent (`-001`, `-002`, …).
- **Remainder:** every piece can be new and the parent retired, or the largest
  piece can stay the parent, with its number and its record.

**Traverse → Split Selected Parcel** cuts a parent by a deed. Set the deed as
the active record, paste or type what it conveys, and pick the point of
beginning. If the description starts somewhere else, pick that point and the
tie calls run to the point of beginning. Deed corners within the fit distance
are held to the parent's corners and lines. A corner further outside is refused.
Courses inside the parent become new lines with the deed's bearings and
distances. Courses along the boundary reuse the parent's lines. Check the
acreages and the largest adjustment, then choose whether the remainder keeps
the number. Every polygon the deed does not take stays under the parent's number.

**More → Divide Parcel** cuts one parcel into equal areas, equal widths, or
lots of a set area with the rest as the remainder. The cuts run parallel to a
bearing, or to a line you pick. **Preview** shows the cuts and the acreages
before anything is saved. The remainder choice is the same as Split.

**Merge** (on the toolbar) joins the selected parcels of one type into one.
The lines between them, and the parent parcels, are retired. Keep one parent's
number or take a new one. Parcels that share a side a hair apart, inside
tolerance, count as touching. The message names the gap when they do not.
**Join parcels that don't touch** makes one multi-polygon parcel out of pieces
that are really separate. Each parcel's other documents are carried onto the
new one.

**More → Separate Multi-Polygon Parcel** makes each polygon its own parcel
again. Separate a parcel before you Divide or Subdivide it.

One parcel number can hold several polygons on GeoPackage and PostgreSQL.
Misclose is the worst polygon's. Area is the total. SQL Server stores several
polygons as one straight MultiPolygon. Merge preserves intact arcs when the
destination geometry type can store them, including GeoPackage and PostGIS
MultiSurface columns. Straight polygon columns store those arcs as segments. A table that
still holds one polygon per row keeps each part as its own current parcel.

**More → Copy Parallel** offsets the selected lines, straight or curved, to the
right or left, into a parcel type or into Connections. Corner points are added.

**More → Stacked Unit** puts another parcel number on the same polygon as the
land parcel: a condo or a common area. There are no new boundary lines. Build
leaves that copy alone.

**More → Subdivide Block** lays lots out on one selected block.

- Set the street bearing, or pick the frontage line. Lot lines run square to it.
- Choose lots of a set width (the leftover is the last lot) or a count of equal
  frontage. Lots can go on both sides of the block. You can start from the
  other end.
- Zoning can require a minimum area and frontage. Preview lists every lot's
  acres and frontage and flags the ones that fail.
- Apply cuts the block under the active record, stores the subdivision, block,
  and lot (from the number you set, northwest to southeast), and stores each
  lot's width and depth.

Labels show the lot and that width by depth, and the acreage when the polygon
is over 1 acre.

Shared boundaries are never copied onto the new record. Neighbors keep using
the same line. Aligning an edge to a neighbor is the job of the Align Edge
plugin.

## History of a parcel

**More → Parcel Lineage** lists the parents and children of one parcel, current
or retired, and the record for each step. Export a CSV, a GraphViz chart, or a
printable page. If the family is larger than the search allows, the page says
so.

**More → Parcel History** plays that family on the map.

- Pick a parcel, current or retired, or type its number. **Whole family** starts
  from the original parcel. Untick it to start from the parcel you picked.
- The first step is that original parcel, before any split. Each later step
  shows the map after that split or merge. A condo stacked on the land stays
  on the map with the land.
- **Play**, the slider, or a click on a step moves through them. **Today** jumps
  to the last step. **History Handout** writes a page with a map, the book and
  page, and the acreages for every step.
- Dates come from each record's recorded date. A record with no date still
  changes the picture, and it sorts last.
- The Parcel History layer includes retired parcels and is time-enabled, so
  QGIS's Temporal Controller (**View → Panels → Temporal Controller**) can show
  the whole fabric on a date when this window is closed.

**More → Parcel Report** is a one-page handout for one parcel: area, record,
other documents, lineage, and a footprint.

## Descriptions and comparisons

**More → Write Legal Description** writes metes and bounds for the polygon
selected in any layer: a fabric parcel, the county's parcels, or a sketch.

- Choose the coordinate system to measure in, the point of beginning (the most
  northwesterly corner, or one you click), and the direction.
- An optional commencement tie starts from a point you click, such as a section
  corner.
- True curves are written with radius, central angle, arc, and chord, tangent
  or non-tangent. Curves that were densified into many vertices are recognized
  again. Near-straight vertices are joined. Holes become LESS AND EXCEPT parts.
  `{str}` in the opening line fills in section, township, and range.
- A self-check reads the boundary calls back from the point of beginning (the
  commencement tie is left out), closes them, and reports the farthest written
  point from the polygon. More than about 0.1 foot is marked not good. If the
  record has a ground-to-grid scale other than 1, the check says so. The
  written distances stay the record distances.

**More → Compare with Existing Parcels** pairs fabric parcels (selected, in
the view, or all) with another parcel layer, by number or by overlap. It lists
area difference, the largest offset, shift, and overlap. **Show Differences on
Map** adds the slivers as a scratch layer.

**Traverse → Compare to Selected Polygon** shows how a traverse fits a polygon
before you create anything.

## Least-squares adjustment

**More → Least-Squares Adjustment** treats each line's record bearing and
distance (a curve by its chord) as an observation between the points at its ends.

- **Consistency check** holds one point and lets the rest float, so record
  dimensions that disagree with their neighbors stand out (a normalized residual
  over 3).
- **Weighted adjustment** holds fixed control (`AdjustmentConstraint` set to XY
  constrained, or **Mark Selected Points as Control**) and weighted control
  (XY weighted, with `QPF_StdDevXY`). A measured dimension weighs twice a record
  one. Computed and estimated dimensions weigh much less.
- Results show the standard error of unit weight, a chi-square test, and the
  worst residuals. Double-click to zoom. **Show Results on Map** draws line
  residuals (red where they disagree), point movements, and error ellipses.
- **Apply to Fabric** moves the points, reshapes their lines (curves keep their
  shape), and rebuilds the parcels. COGO dimensions are not changed.

The solver is included. A network of thousands of points may be slow.

## Import, export, and the tax roll

**More → Import / Export** stays open. A progress bar names the layer and how
far the copy has got.

**Parcel layer.** A shapefile, a GeoPackage, or a polygon layer already on the
map, for an office that was not keeping a fabric.

- **Parcels.** Each parcel id becomes its own record. Type a book and page when
  you have them. Leave both blank when you don't. Map a recorded-date field if
  you have one. Do not map a last-edited date, or Parcel History will show
  parcels from their last edit. **Build split history** links each suffix to the
  lower number it was cut from, when the shape fits a notch in that parcel, or
  else to parent `000`. A number cannot prove a split, so these are marked
  **Inferred split** and left out of the tax-roll change list. An import never
  retires anything. A parcel with no number, or an all-zero number such as
  `00-00-00-00000-000`, shares one record named "Existing parcels". **Use the
  active record** files the whole layer under one record instead. A text field
  keeps leading zeros. `CalculatedArea` is the polygon area in square feet.
  Build later replaces that with the area from COGO. Boundary lines and corner
  points are traced afterwards. A line between two parcels is stored once.
  Several polygons with the same number become one parcel, and true curves stay
  curves where the database allows them. The same outline is imported once. A
  condo on that outline is **Stacked Unit**.
- **Lots, Blocks, and Subdivisions.** These are reference layers, not the tax
  parcels. A lot drawn with Subdivide Block stays in Parcels. Importing any of
  them, in any order, fills each current parcel's empty subdivision, block, and
  lot. A lot goes to the parcel with its number, or else to the parcel it lies
  in. Several lots read `1-3,5`. Where lots overlap, the one that fits the
  parcel best counts.
- You can also map created-by and last-edited-by. A blank source user stays
  blank. A shared corner keeps the first parcel's names.
- **Sync** is for running the county's parcel layer and this fabric side by
  side. It retires a current parcel whose number has left the source, imports
  one that is new, and reports one whose outline moved so you can split, merge,
  or resurvey it yourself. It previews the counts first. A parcel left retired
  by an edit that failed is restored when the source still has it unchanged.

**Create Missing Lines and Points** (on the More menu) traces lines and corners
for parcels already in the fabric that do not have them yet. The progress line
reads how many parcels are done and how many are left.

**ArcGIS Pro fabric.** A file geodatabase or GeoPackage export: `Records`,
`Points`, `Connections`, each parcel type, and that type's lines. Values copy
by field name, including GlobalIDs and record links. Each Pro type lands in
`Parcels` and `Parcel_Lines` with its `ParcelType`. Z and M are dropped.
Import into an empty fabric.

**LandXML.** Parcels from Civil 3D, Carlson, Trimble Business Center, and
similar. Shared lines are added once and built under the active record. Names
and areas come across. Coordinates must already be in the fabric's coordinate
system. The file is read as data. A DTD or an entity in the XML is refused.

**DXF export.** Current lines, connections, points, and parcels, with symbols
and labels, for the whole fabric or the current view.

**Tax roll.** Current parcels go to `F_county_mmddyyyy_parcels.shp` in the
fabric's coordinate system, with `PARCELNO`, `ACRES`, `TYPE`, `SUBDIV`,
`BLOCK`, and `LOT`. Curves become straight segments. A CSV lists lineage since
a date you pick: date, operation, parent number, child number, book, page, and
child acres. Inferred splits are left out of that list. The file date is only
the name of the shapefile.

On a Florida strap the parcel number and the tax-roll id are the same text
(`02-5S-17-09063-000`). Parcel ID on the parcel is the piece without section,
township, and range (`09063-000`). The split is the suffix.

## House numbers

**More → Address Lots (NENA)** asks the NENA Addressing and RCL Tools plugin
for a house number for each selected lot, using that plugin's ranging, parity,
and spacing, the nearest centerline, and a point inside the lot. Review the
list, untick or edit a number, then **Write Addresses**. The numbers are added
to the NENA address layer's edits for you to save. That plugin must be
installed, with its centerline and address layers chosen.

## Several editors, and a fabric that only grows

**Fabric Settings → Multi-user** installs database rules on PostgreSQL, SQL
Server, or GeoPackage. Once a feature is retired, `RetiredByRecord` cannot be
cleared, and fabric features cannot be deleted. Split, Divide, Merge, and
Subdivide read the parcel again before retiring it, so two editors cannot split
the same one. Installing the rules needs a login that may create them.

**Fabric Settings → Maintenance** is for a database that keeps every retired
row. **Create Indexes** indexes the fields that current-parcel queries filter
and join on. Opening a fabric already adds a spatial index on Parcels and on
Parcel Lines. **Update Statistics** and **Reclaim Space** are the other two
buttons.

Saving a merge, split, or build on SQL Server or PostgreSQL runs in one database
transaction. If the new parcel cannot be written, the parents are not left
retired with nothing in their place.

## Read Deed (AI)

**Traverse → Read Deed (AI)** is optional. Deterministic paste and typing need
no model.

1. **Read Document.** Each page of a PDF, PNG, JPG, or TIF is rendered and read
   by a vision model. Text already inside a PDF is not used. The default local
   model is [Ollama](https://ollama.com) `deepseek-ocr` (`ollama pull deepseek-ocr`).
   `qwen2.5vl` and `gemma4` also work. You can edit the transcript.
2. **Find Description.** The legal description is taken from "Commence" or
   "Begin at" through the last "Point of Beginning". **Ask AI to Find It** is
   the fallback.
3. **Extract Calls.** The COGO parser reads the calls first. **Ask AI About
   Unread Calls** sends only the clauses the parser could not read. The model
   must quote the deed. An answer is rejected when the quote is not in the deed
   or the numbers are not in the quote. Calls read by the model are shown in
   orange.
4. Closure and area update as the calls come in. Nothing is loaded into Traverse
   until you tick that you checked every call against the deed. The deed can be
   attached to the active record.

PDF pages are rendered with Qt's PDF module, GDAL's PDF driver, or Poppler's
`pdftoppm`, whichever this QGIS has.

**Fabric Settings → AI Services**, or **AI Settings** inside Read Deed, selects
Ollama, OpenAI, LM Studio, or a custom OpenAI-compatible server. Each service
remembers its base URL, the model that reads pages, and the model that reads
descriptions and calls. The page-reading model must accept images. A custom
server must implement `POST /chat/completions` in the OpenAI chat format.
`GET /models` is optional if you type the model ids.

API keys use QGIS's encrypted Authentication Manager. Create a **Basic**
configuration with username `api-key` and the key as the password. The key is
sent as a Bearer token. The username is not sent. The plugin stores the
credential id in your QGIS profile, not in the fabric.

A hosted service receives the page images or the deed text and may charge for
them. Opening the dialog does not call the service. The address you are about
to use is shown in Read Deed. HTTPS is required except on loopback. Proxies and
redirects are off.

The Ollama address must be `localhost`, `127.0.0.1`, or `::1`. Cloud-tagged
models are refused. For a machine that should never call out, set
`OLLAMA_NO_CLOUD=1` and restart Ollama. See the
[Ollama FAQ](https://docs.ollama.com/faq).

## Tables

| Table | Geometry | What it holds |
| --- | --- | --- |
| `Records` | MultiPolygon | One row per plat, deed, or survey, plus the footprint of what it created |
| `Points` | Point | Parcel corners |
| `Parcels` | MultiSurface, or MultiPolygon on SQL Server | Every parcel type. `ParcelType`, `ParcelNumber`, and its parts |
| `Parcel_Lines` | CompoundCurve | Boundary lines with COGO dimensions and `ParcelType` |
| `Connections` | CompoundCurve | Ties that carry COGO and do not bound a parcel |
| `Parcel_Lineage` | none | Parent, child, record, and operation |
| `Parcel_Documents` | none | Extra deeds on a parcel, besides the record that created or retired it |
| `Lots`, `Blocks`, `Subdivisions` | polygon | Reference layers from an import. Not the tax parcels |
| `QPF_Settings` | none | Parcel types, foot definition, tolerance, documents, numbering |

Plugin fields added beside the Pro names are `ParcelType`, `ParcelNumber`,
`Section`, `Township`, `Range`, `ParcelID`, `ParcelSeq`, `SplitNo`,
`ParentNumber`, `Book`, `Page`, and the `QPF_` fields. Pro keeps one table per
parcel type. This plugin uses one table, so an export back to Pro splits on
`ParcelType`.

Before you trust a round trip with a fabric exported from Pro before version 1,
check the Records date and type field names, and the coded values of
`COGOType`, `StatedAreaUnit`, and `AdjustmentConstraint`.

## Tests

COGO math, with no QGIS:

    python -m pytest tests

QGIS tests on Windows:

    set QT_QPA_PLATFORM=offscreen
    "C:\Program Files\QGIS 4.2.3\bin\python-qgis.bat" -m unittest tests.test_qgis -v

## Not in this version

Export back to an ArcGIS Pro fabric, DynAdjust for very large networks, and
branch-versioning edit sessions on PostgreSQL are still ahead of 1.0.

## License

GPL-2.0-or-later. `core/wb_engine.py` and `core/wb_legal.py` are copied from
COGO Workbench, by the same author, under the same license.
