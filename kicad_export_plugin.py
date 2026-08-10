#!/usr/bin/env python3
"""
KiCad PCB Export Plugin
Adds export menu items to KiCad's toolbar for the currently open board.
Exports Gerber, drill, BOM, pick-and-place, and schematic PDF files.
"""

import os
import sys
import subprocess
import re
import shutil
import json
import wx
import pcbnew


class ExportProgressDialog(wx.Dialog):
    def __init__(self, parent):
        super().__init__(parent, title="PCB Export", size=(500, 400),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.log_ctrl = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP)
        sizer.Add(self.log_ctrl, 1, wx.EXPAND | wx.ALL, 10)

        self.close_btn = wx.Button(panel, wx.ID_CLOSE, "Close")
        self.close_btn.Disable()
        sizer.Add(self.close_btn, 0, wx.ALIGN_CENTER | wx.BOTTOM, 10)

        panel.SetSizer(sizer)
        self.close_btn.Bind(wx.EVT_BUTTON, self.on_close)
        self.Centre()

    def add_step(self, step_name):
        self.log_ctrl.AppendText(f"  {step_name}...\n")
        self.log_ctrl.ShowPosition(self.log_ctrl.GetLastPosition())

    def update_step(self, index, success, error_msg=""):
        lines = self.log_ctrl.GetValue().split("\n")
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped.endswith("...") and i == index:
                base = stripped.rstrip(".")
                if success:
                    lines[i] = f"  {base} -> SUCCESS"
                else:
                    lines[i] = f"  {base} -> FAILED: {error_msg}"
                break
        self.log_ctrl.SetValue("\n".join(lines))
        self.log_ctrl.ShowPosition(self.log_ctrl.GetLastPosition())

    def finish(self):
        self.close_btn.Enable()

    def on_close(self, event):
        self.Close()


class KiCadExportPlugin(pcbnew.ActionPlugin):
    def defaults(self):
        self.name = "PCB Exporter"
        self.category = "Manufacturing"
        self.description = "Export manufacturing files from the current board"
        self.show_toolbar = True

    def Run(self):
        board = pcbnew.GetBoard()
        if board is None:
            wx.MessageBox("No board is currently open.", "Export", wx.OK | wx.ICON_WARNING)
            return

        board_path = board.GetFileName()
        if not board_path:
            wx.MessageBox("Board has not been saved yet.", "Export", wx.OK | wx.ICON_WARNING)
            return

        project_dir = os.path.dirname(board_path)
        output_dir = os.path.join(project_dir, "output")
        if os.path.exists(output_dir):
            shutil.rmtree(output_dir)
        os.makedirs(output_dir)

        dlg = ExportProgressDialog(None)
        dlg.Show()
        wx.SafeYield()

        modifications = self._load_modifications(project_dir)
        if modifications is None:
            modifications = []

        all_steps = [
            ("Gerber export", lambda: self._export_gerber(board, os.path.join(output_dir, "gerber"))),
            ("ODB++ export", lambda: self._export_odb(board, output_dir)),
            ("Drill export", lambda: self._export_drill(board, os.path.join(output_dir, "gerber"))),
            ("Board2PDF export", lambda: self._export_board2pdf(board_path, output_dir))
        ]

        if modifications:
            for mod in modifications:
                mod_name = mod.get("name", "unknown")
                ignored = mod.get("ignored_components", [])
                mod_dir = os.path.join(output_dir, mod_name)
                os.makedirs(mod_dir, exist_ok=True)

                all_steps.append((f"[{mod_name}] Set DNP on PCB", lambda ig=ignored: self._set_pcb_dnp(board, ig)))
                all_steps.append((f"[{mod_name}] Save PCB", lambda: self._save_board(board)))
                all_steps.append((f"[{mod_name}] Reload board", lambda: self._reload_board(board)))
                all_steps.append((f"[{mod_name}] Set DNP on schematic", lambda ig=ignored: self._set_schematic_dnp(board, ig)))
                all_steps.append((f"[{mod_name}] Pick-and-place export", lambda d=mod_dir, ig=ignored: self._export_pick_and_place(board, d, ig)))
                all_steps.append((f"[{mod_name}] BOM export", lambda d=mod_dir, ig=ignored: self._export_bom(board, d, ig)))
                all_steps.append((f"[{mod_name}] Schematic PDF export", lambda d=mod_dir, ig=ignored: self._export_schematic_pdf(board, d, ig)))
                all_steps.append((f"[{mod_name}] Interactive BOM export", lambda d=mod_dir, ig=ignored: self._export_interactive_bom(board, d, ig)))
                all_steps.append((f"[{mod_name}] Clear DNP on schematic", lambda ig=ignored: self._clear_schematic_dnp(board, ig)))
                all_steps.append((f"[{mod_name}] Clear DNP on PCB", lambda ig=ignored: self._clear_pcb_dnp(board, ig)))
                all_steps.append((f"[{mod_name}] Save PCB", lambda: self._save_board(board)))
                all_steps.append((f"[{mod_name}] Reload board", lambda: self._reload_board(board)))
        else:
            all_steps.append(("Pick-and-place export", lambda: self._export_pick_and_place(board, output_dir)))
            all_steps.append(("BOM export", lambda: self._export_bom(board, output_dir)))
            all_steps.append(("Schematic PDF export", lambda: self._export_schematic_pdf(board, output_dir)))
            all_steps.append(("Interactive BOM export", lambda: self._export_interactive_bom(board, output_dir)))

        for i, (step_name, func) in enumerate(all_steps):
            dlg.add_step(step_name)
            wx.SafeYield()
            try:
                success, error = func()
                dlg.update_step(i, success, error)
            except Exception as e:
                dlg.update_step(i, False, str(e))
            wx.SafeYield()

        self._rename_output_files(board, output_dir)
        dlg.finish()


    def _export_gerber(self, board, output_dir):
        os.makedirs(output_dir, exist_ok=True)
        board_path = board.GetFileName()
        layer_count = board.GetCopperLayerCount()
        internal = [f"In{i}.Cu" for i in range(1, layer_count - 1)]
        layers = "F.Cu," + ",".join(internal) + ",B.Cu,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts"

        cmd = [
            "kicad-cli", "pcb", "export", "gerbers",
            "--layers", layers,
            "--subtract-soldermask",
            "--use-drill-file-origin",
            "-o", output_dir + "/",
            board_path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            return False, result.stderr.strip() or f"exit code {result.returncode}"
        return True, ""


    def _export_odb(self, board, output_dir):
            os.makedirs(output_dir, exist_ok=True)
            board_path = board.GetFileName()
            board_name = os.path.splitext(os.path.basename(board_path))[0]
            odb_path = os.path.join(output_dir, board_name + "_odb.zip")
            cmd = [
                "kicad-cli", "pcb", "export", "odb",
                "-o", odb_path,
                board_path
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                return False, result.stderr.strip() or f"exit code {result.returncode}"
            return True, ""

    
    def _export_drill(self, board, output_dir):
        os.makedirs(output_dir, exist_ok=True)
        board_path = board.GetFileName()
        cmd = [
            "kicad-cli", "pcb", "export", "drill",
            "--format", "excellon",
            "--drill-origin", "plot",
            "--excellon-units", "mm",
            "-o", output_dir + "/",
            board_path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            return False, result.stderr.strip() or f"exit code {result.returncode}"
        return True, ""


    def _export_pick_and_place(self, board, output_dir, ignored_components=None):
        board_path = board.GetFileName()
        board_name = os.path.splitext(os.path.basename(board_path))[0]
        pos_path = os.path.join(output_dir, board_name + "_pos.csv")

        cmd = [
            "kicad-cli", "pcb", "export", "pos",
            "--format", "csv",
            "--units", "mm",
            "-o", pos_path,
            board_path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            return False, result.stderr.strip() or f"exit code {result.returncode}"

        if ignored_components:
            self._filter_csv(pos_path, ignored_components)

        return True, ""


    def _filter_csv(self, csv_path, ignored_components):
        if not os.path.isfile(csv_path):
            return
        with open(csv_path, "r") as f:
            lines = f.readlines()
        if not lines:
            return
        header = lines[0]
        filtered = [header]
        for line in lines[1:]:
            parts = line.strip().split(",")
            if parts:
                ref = parts[0].strip().strip('"')
                if ref not in ignored_components:
                    filtered.append(line)
        with open(csv_path, "w") as f:
            f.writelines(filtered)


    def _export_bom(self, board, output_dir, ignored_components=None):
        board_path = board.GetFileName()
        board_name = os.path.splitext(os.path.basename(board_path))[0]
        bom_path = os.path.join(output_dir, board_name + "_bom.csv")

        components = {}
        for fp in board.GetFootprints():
            ref = fp.GetReference()
            if ignored_components and ref in ignored_components:
                continue
            val = fp.GetValue()
            footprint = fp.GetFPID().GetLibItemName().GetChars()

            # Read attributes
            types = "Undefined"
            attrs = fp.GetAttributes()
            if attrs & pcbnew.FP_EXCLUDE_FROM_BOM:
                continue
            if attrs & pcbnew.FP_SMD:
                types = "SMD"
            elif attrs & pcbnew.FP_THROUGH_HOLE:
                types = "Through hole"
            # Get description from footprint fields
            description = ""
            try:
                # KiCad 7+ uses GetFields()
                for field in fp.GetFields():
                    if field.GetName() == "Description":
                        description = field.GetText()
                    if field.GetName() == "Footprint_bom":
                        footprint = field.GetText()
            except (AttributeError, TypeError):
                try:
                    # Fallback: try GetProperties() for older versions
                    props = fp.GetProperties()
                    if props and "Description" in props:
                        description = props["Description"]
                    if props and "Footprint_bom" in props:
                        footprint = props["Footprint_bom"]
                except AttributeError:
                    pass  # Field access not available
            
            key = (val, description, footprint, types)
            if key not in components:
                components[key] = []
            components[key].append(ref)

        def numeric_sort_key(ref):
            """Sort references by number (e.g., R1, R2, R10 instead of R1, R10, R2)"""
            # Extract the numeric part for sorting
            match = re.match(r'([A-Za-z]+)(\d+)', ref)
            if match:
                prefix, num = match.groups()
                return (prefix, int(num))
            else:
                # For references without numbers, sort alphabetically
                return (ref, 0)

        counter = 1
        with open(bom_path, "w", newline="") as f:
            f.write(",References,Value,Description,Footprint,Quantity,Type\n")
            
            # Sort groups by reference value alphabetically (global sort)
            sorted_groups = sorted(
                components.items(),
                key=lambda x: numeric_sort_key(x[1][0]) if x[1] else x[0][0]
            )
            
            for key, refs in sorted_groups:
                val, description, footprint, types = key
                # Sort references within each group by number
                refs_sorted = sorted(refs, key=numeric_sort_key)
                refs_str = ", ".join(refs_sorted)
                f.write(f'{counter},"{refs_str}","{val}","{description}","{footprint}",{len(refs)},"{types}"\n')
                counter += 1
        return True, ""


    def _export_schematic_pdf(self, board, output_dir, ignored_components=None):
        board_path = board.GetFileName()
        project_dir = os.path.dirname(board_path)
        board_name = os.path.splitext(os.path.basename(board_path))[0]

        sch_file = None
        for f in os.listdir(project_dir):
            if f.endswith(".kicad_sch"):
                sch_path = os.path.join(project_dir, f)
                if os.path.splitext(f)[0] == board_name:
                    sch_file = sch_path
                    break
        if sch_file is None:
            for f in os.listdir(project_dir):
                if f.endswith(".kicad_sch"):
                    sch_file = os.path.join(project_dir, f)
                    break

        if not sch_file:
            return False, "No schematic file found"

        pdf_path = os.path.join(output_dir, board_name + "_schematic.pdf")
        cmd = [
            "kicad-cli", "sch", "export", "pdf",
            "-o", pdf_path,
            sch_file
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            return False, result.stderr.strip() or f"exit code {result.returncode}"
        return True, ""


    def _find_ibom_script(self):
        kicad_dirs = self._get_kicad_dirs()
        search_dirs = []
        for d in kicad_dirs:
            search_dirs.append(os.path.join(d, "scripting", "plugins"))
            search_dirs.append(os.path.join(d, "plugins"))
            search_dirs.append(os.path.join(d, "3rdparty", "plugins"))

        for root_dir in search_dirs:
            if not os.path.isdir(root_dir):
                continue
            for dirpath, dirnames, filenames in os.walk(root_dir):
                depth = dirpath[len(root_dir):].count(os.sep)
                if depth >= 3:
                    dirnames.clear()
                    continue
                for name in filenames:
                    if name in ("generate_interactive_bom", "generate_interactive_bom.py"):
                        return os.path.join(dirpath, name)
        return None


    def _export_interactive_bom(self, board, output_dir, ignored_components=None):
        ibom_script = self._find_ibom_script()
        if ibom_script is None:
            return False, "InteractiveHtmlBom plugin not found"
        board_path = board.GetFileName()
        board_name = os.path.splitext(os.path.basename(board_path))[0]
        env = os.environ.copy()
        env["INTERACTIVE_HTML_BOM_NO_DISPLAY"] = "1"

        cmd = [
            ibom_script,
            board_path,
            "--dest-dir", output_dir,
            "--name", f"{board_name}-ibom",
            "--no-browser",
            "--include-nets",
            "--highlight-pin1", "all",
            "--show-fields", "Value,Description,Footprint_bom",
            "--group-fields", "Value,Description,Footprint_bom",
        ]

        result = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            return False, result.stderr.strip() or f"exit code {result.returncode}"
        return True, ""


    def _find_board2pdf_script(self):
        kicad_dirs = self._get_kicad_dirs()
        search_dirs = []
        for d in kicad_dirs:
            search_dirs.append(os.path.join(d, "scripting", "plugins"))
            search_dirs.append(os.path.join(d, "plugins"))
            search_dirs.append(os.path.join(d, "3rdparty", "plugins"))

        for root_dir in search_dirs:
            if not os.path.isdir(root_dir):
                continue
            for dirpath, dirnames, filenames in os.walk(root_dir):
                depth = dirpath[len(root_dir):].count(os.sep)
                if depth >= 3:
                    dirnames.clear()
                    continue
                for name in filenames:
                    if name in ("board2pdf-cli.py", "board2pdf_cli.py", "board2pdf-cli", "board2pdf_cli"):
                        return os.path.join(dirpath, name)
        return None


    def _export_board2pdf(self, board_path, output_dir):
        b2p_script = self._find_board2pdf_script()
        if b2p_script is None:
            return False, "board2pdf-cli plugin not found"

        project_dir = os.path.dirname(board_path)
        plugin_dir = os.path.dirname(os.path.abspath(__file__))
        config_src = os.path.join(plugin_dir, "board2pdf.config.ini")
        config_dst = os.path.join(project_dir, "board2pdf.config.ini")

        if os.path.isfile(config_src) and not os.path.isfile(config_dst):
            shutil.copy2(config_src, config_dst)

        cmd = [
            "python3",
            b2p_script,
            board_path,
            "--ext", "_Assembly",
            "--log", "INFO"
        ]

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=output_dir)
        if result.returncode != 0:
            return False, result.stderr.strip() or f"exit code {result.returncode}"
        return True, ""


    def _get_board_name(self, board):
        board_path = board.GetFileName()
        board_name = os.path.splitext(os.path.basename(board_path))[0]
        title_block = board.GetTitleBlock()
        revision = title_block.GetRevision().strip()
        if revision and not board_name.endswith(f"_v{revision}"):
            board_name = f"{board_name}_v{revision}"
        return board_name

    def _rename_output_files(self, board, output_dir):
        old_prefix = os.path.splitext(os.path.basename(board.GetFileName()))[0]
        new_prefix = self._get_board_name(board)
        if old_prefix == new_prefix:
            return
        for dirpath, dirnames, filenames in os.walk(output_dir):
            for fname in filenames:
                if fname.startswith(old_prefix):
                    new_name = fname.replace(old_prefix, new_prefix, 1)
                    os.rename(os.path.join(dirpath, fname), os.path.join(dirpath, new_name))


    def _get_kicad_dirs(self):
        kicad_dirs = []
        for base in [
            os.path.expanduser("~/.kicad"),
            os.path.expanduser("~/.local/share/kicad"),
            "/usr/share/kicad",
        ]:
            if not os.path.isdir(base):
                continue
            versions = []
            for entry in os.listdir(base):
                if re.match(r"^\d+\.\d+$", entry):
                    versions.append(entry)
            versions.sort(key=lambda v: [int(x) for x in v.split(".")], reverse=True)
            if versions:
                kicad_dirs.append(os.path.join(base, versions[0]))
            else:
                kicad_dirs.append(base)
        return kicad_dirs


    def _load_modifications(self, project_dir):
        mod_file = os.path.join(project_dir, "mod.json")
        if not os.path.isfile(mod_file):
            return None
        try:
            with open(mod_file, "r") as f:
                data = json.load(f)
            mods = data.get("modifications", [])
            if not isinstance(mods, list):
                wx.MessageBox(f"Invalid format in mod.json: 'modifications' must be a list", "Error", wx.OK | wx.ICON_ERROR)
                return None
            return mods
        except json.JSONDecodeError as e:
            wx.MessageBox(f"Invalid JSON in mod.json:\n{e}", "Error", wx.OK | wx.ICON_ERROR)
            return None
        except IOError as e:
            wx.MessageBox(f"Cannot read mod.json:\n{e}", "Error", wx.OK | wx.ICON_ERROR)
            return None


    def _set_pcb_dnp(self, board, ignored_components):
        if not ignored_components:
            return True, ""
        for fp in board.GetFootprints():
            ref = fp.GetReference()
            if ref in ignored_components:
                fp.SetDNP(True)
                fp.SetExcludedFromBOM(True)
                fp.SetExcludedFromPosFiles(True)
        return True, ""


    def _clear_pcb_dnp(self, board, ignored_components):
        if not ignored_components:
            return True, ""
        for fp in board.GetFootprints():
            ref = fp.GetReference()
            if ref in ignored_components:
                fp.SetDNP(False)
                fp.SetExcludedFromBOM(False)
                fp.SetExcludedFromPosFiles(False)
        return True, ""


    def _save_board(self, board):
        board_path = board.GetFileName()
        if board_path:
            pcbnew.SaveBoard(board_path, board)
        return True, ""


    def _reload_board(self, board):
        board_path = board.GetFileName()
        if board_path:
            pcbnew.LoadBoard(board_path)
        return True, ""


    def _find_schematic_files(self, project_dir):
        sch_files = []
        for f in os.listdir(project_dir):
            if f.endswith(".kicad_sch"):
                sch_files.append(os.path.join(project_dir, f))
        return sch_files


    def _set_schematic_dnp(self, board, ignored_components):
        if not ignored_components:
            return True, ""
        board_path = board.GetFileName()
        project_dir = os.path.dirname(board_path)
        sch_files = self._find_schematic_files(project_dir)
        if not sch_files:
            return False, "No schematic files found"
        self._sch_dnp_backup_contents = {}
        for sch_file in sch_files:
            with open(sch_file, "r") as f:
                content = f.read()
            self._sch_dnp_backup_contents[sch_file] = content
            modified = content
            for ref in ignored_components:
                pattern = f'(property "Reference" "{ref}"'
                idx = modified.find(pattern)
                while idx != -1:
                    search_start = max(0, idx - 500)
                    block_start = modified.rfind("(symbol", search_start, idx)
                    if block_start != -1:
                        block_text = modified[block_start:idx]
                        block_modified = block_text
                        for flag, old, new in [
                            ("(in_bom ", "yes", "no"),
                            ("(in_pos_files ", "yes", "no"),
                            ("(dnp ", "no", "yes"),
                        ]:
                            old_val = flag + old + ")"
                            new_val = flag + new + ")"
                            block_modified = block_modified.replace(old_val, new_val, 1)
                        delta = len(block_modified) - len(block_text)
                        modified = modified[:block_start] + block_modified + modified[idx:]
                        idx = modified.find(pattern, idx + delta + 1)
                    else:
                        idx = modified.find(pattern, idx + 1)
            with open(sch_file, "w") as f:
                f.write(modified)
        return True, ""


    def _clear_schematic_dnp(self, board, ignored_components):
        if not ignored_components:
            return True, ""
        if hasattr(self, "_sch_dnp_backup_contents"):
            for sch_file, content in self._sch_dnp_backup_contents.items():
                with open(sch_file, "w") as f:
                    f.write(content)
        return True, ""


KiCadExportPlugin().register()
