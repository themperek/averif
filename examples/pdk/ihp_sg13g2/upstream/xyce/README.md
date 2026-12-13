# Upstream Xyce MOS sources (not loaded by Spectre)

From
[IHP-Open-PDK `libs.tech/xyce/models`](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/main/ihp-sg13g2/libs.tech/xyce/models).

| File | Role |
| :--- | :--- |
| `cornerMOSlv.lib` | `mos_tt` / `mos_ss` / `mos_ff` scale factors |
| `sg13g2_moslv_parm.lib` | Full PSP LV model cards (Xyce expressions) |

Input only for `../../scripts/gen_spectre_corners.py` → `../../{tt,ss,ff,mc}.scs`.
