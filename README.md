# KiCad PCB Export Plugin

Action plugin that exports manufacturing files from the currently open board.

## Installation

Copy `kicad_export_plugin.py` to KiCad's scripting plugins directory. The `board2pdf.config.ini` file will be automatically copied to your project on first run if it doesn't already exist, so any project-level customizations are preserved.

- **Linux:** `~/.local/share/kicad/<version>/scripting/plugins/`
- **Windows:** `%APPDATA%\kicad\<version>\scripting\plugins\`
- **macOS:** `~/Library/Application Support/kicad/<version>/scripting/plugins/`

Restart KiCad after installation.

## Usage

1. Open a PCB in KiCad
2. **Tools → External Plugins → PCB Exporter**

## Exported Files

Output directory: `<project>/output/`

| File | Description |
|------|-------------|
| `gerber/*.gbr` | Gerber files (copper, silk, mask, edge) |
| `gerber/*.drl` | Excellon drill files |
| `*_pos.csv` | Pick-and-place CSV |
| `*_odb.zip` | Zip archive with ODB++ |
| `*_bom.csv` | Bill of Materials |
| `*_schematic.pdf` | Schematic PDF |
| `*_ibom.html` | Interactive BOM (requires plugin) |
| `*_board.pdf` | Board fabrication PDF (requires board2pdf) |

## Modifications

Create `mod.json` in your project directory to export different variants with ignored components:

```json
{
  "modifications": [
    {
      "name": "Mod1",
      "ignored_components": ["R1", "C1", "U2"]
    },
    {
      "name": "Mod2",
      "ignored_components": ["R5", "LED1"]
    }
  ]
}
```

Each modification creates a subfolder in `output/` containing:
- Pick-and-place CSV
- BOM CSV
- Schematic PDF
- Interactive BOM

If no `modification.json` exists, full BOM/PnP/schematic/ibom are exported to `output/` directly.

## Requirements

- KiCad 7+ with `kicad-cli`
- InteractiveHtmlBom plugin (optional) for HTML BOM export
- board2pdf plugin (optional) for fabrication PDF export
