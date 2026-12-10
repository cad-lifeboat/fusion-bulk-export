Fusion Bulk Export {version}
============================

Saves your Autodesk Fusion designs to your own computer, as Fusion archives (.f3d)
and STEP files under their real names, in your project and folder layout, together
with your other files (PDFs, uploads). Drawings (DXF, DWG, PDF) are off by default: check "Drawings" in the dialog to save them. More formats for each design
(IGES, SAT, SMT, STL, 3MF, OBJ, USD) are off by default: choose them under
"Also save designs as". Fusion for personal use writes SMT, STL, 3MF, and OBJ;
its license refuses IGES and SAT, and the report says so.
Electronics (boards, schematics, libraries: EAGLE files, PDF, and STEP) are off by default:
check "Electronics" in the dialog to save them. This needs Fusion from May 2026 or later (its
electronics export is a preview). It only reads: nothing in your Fusion
account is changed.

You need Fusion installed and signed in, on macOS or Windows. Nothing else.


1. Install
----------
macOS:   double-click "Install (macOS).command".
         It is not signed, so the first time macOS (Gatekeeper) refuses to open it:
         right-click it, choose Open, then Open again. If there is no Open button, go
         to System Settings > Privacy & Security, scroll down, and click Open Anyway.
Windows: double-click "Install (Windows).bat".
         If Windows SmartScreen warns you, click More info, then Run anyway.

The installer copies the FusionBulkExport folder into Fusion's add-ins folder.
After that you can delete this download.


2. Switch it on in Fusion (once)
--------------------------------
In Fusion press Shift+S (Utilities > Add-Ins > Scripts and Add-Ins). Find
FusionBulkExport in the list: type its name in Search, or check Add-ins under Type
on the left. Check its Run on Startup box first, then switch Run on. The window
closes when you switch it on; that is normal.

If FusionBulkExport is not in the list (or you prefer not to run the installer):
move the FusionBulkExport folder somewhere it can stay, such as Documents, then
click the "+" at the top of the list and choose the add-in's folder. Check Run on
Startup first, then switch Run on, as above.


3. Export
---------
Open the Utilities tab and click Fusion Bulk Export (the orange cube in the
ADD-INS group). Check "Save to" (Browse... picks another folder; it is remembered),
choose Everything or check projects and folders, and click Export. "Also save other
files (PDFs, uploads)" is on by default, and so is "Also save a STEP file for each
design": keep it, since a STEP opens in almost any CAD program and an .f3d only in
Fusion. "Older versions of a design" says what happens to the files this export
wrote for a design's older versions once its newest is saved: moved into the "Older
versions" folder (the default), kept beside the newest, or deleted (only if you pick
Delete; nothing else the export saved is ever deleted). "Tool libraries" (on by
default) saves your CAM tool libraries first, one .json file each, in the "Tool
libraries" folder; to use one again in Fusion: Manufacture > Tool Library,
right-click a library folder > Import. "Also build .f3z for assemblies" (off by
default) also writes, beside each assembly's .f3d, an .f3z holding it and every
design inserted into it, built from the exported .f3d files (which are never
changed); Fusion's own File > Export .f3z re-saves each design and may differ.
Fusion cannot be used while it exports:
leave it open and signed in until the summary appears. It gives the counts and the
paths of the output folder and of index.html, a report of everything saved and
anything that failed. Electronics left out (the box is unchecked, or Fusion is too old)
are counted as "can't be exported by an add-in": not failures.
Drawings are off by default. When you check the box, they come last in each export. Fusion may
show an Autodesk error report after a drawing; your files are complete; you can close it.
Fusion can take minutes to open a drawing. If Fusion closes while it works on one, the next
export skips that drawing and the dialog offers "Retry drawings that closed Fusion".
Electronics work the same way: they come after the drawings, one file at a time, and the dialog
offers "Retry electronics that closed Fusion".
Open index.html in the output folder to browse your designs with their pictures, in
any web browser, without Fusion and offline. It holds your names: keep it private.
If the run gets into trouble (designs failing in a row, a full disk) it pauses and
asks "Try again now?": OK carries on, Cancel stops. Run it again on the same folder to
continue, retry failures or pick up new designs.

On Windows, keep the output folder short (such as C:\FusionExport); its own path can
be at most 200 characters. Names are cut at 64 characters, and a file whose full path
is still over 260 characters is saved but may not open from Explorer; the summary and
index.html say how many there are.


Big account?
------------
With hundreds or thousands of designs, export one project or folder first and look
at the result. Then do the rest into the same output folder: finished designs are
skipped, so nothing is done twice. Time varies a lot with design size.
Long runs can make Fusion use more memory. If Fusion itself holds too much for a
while, the export stops itself; close Fusion, open it again and export to the same
folder to carry on. If other programs use up the memory instead, it goes on, and when the
computer stays critically short of memory the report says that closing other
programs may speed it up.


Help
----
Instructions, questions, and bug reports:
https://github.com/cad-lifeboat/fusion-bulk-export

Your output folder's manifest.json, index.html, index.csv and logs contain your
design names. Keep them private and do not attach them to issues. errors.log in the
add-in folder (and the error text the dialog offers to copy) leaves out paths and
project and design names, so it can be pasted into an issue; read it first anyway.

Not affiliated with Autodesk. Autodesk and Fusion are trademarks of Autodesk, Inc.

