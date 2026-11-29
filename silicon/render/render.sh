#!/usr/bin/env bash
# Render the signed-off layout as the images on the website.
# needs: KLayout (klayout -zz), Python with numpy and Pillow.
# usage: silicon/render/render.sh <path to 6_final.gds> <dir with 6_final.v/.def> <out dir>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
gds="$1"; netdir="$2"; out="$3"
mkdir -p "$out"
declare -A L=([nwell]=64/20 [diff]=65/20 [poly]=66/20 [li1]=67/20 [met1]=68/20 [met2]=69/20 [met3]=70/20 [met4]=71/20 [met5]=72/20)
for name in "${!L[@]}"; do
  klayout -zz -r "$here/layer_mask.py" -rd gds="$gds" -rd src="${L[$name]}" -rd out="$out/m_$name.png" -rd size=2000
  klayout -zz -r "$here/layer_mask.py" -rd gds="$gds" -rd src="${L[$name]}" -rd out="$out/d_$name.png" -rd w=1800 -rd h=1200 -rd box=200,230,290,290
done
(cd "$out" && python3 "$here/composite.py")
python3 "$here/flop_positions.py" "$netdir" "$out/flops.json"
echo "wrote $out/die.jpg, $out/die-cells.jpg, $out/flops.json"
