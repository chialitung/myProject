#!/usr/bin/env bash
# Install only the tested CPU runtime and weights from the local P0 cache.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
src=.runtime/p0-meeting
asr="$src/sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20"
dest=.runtime/models/meeting
mkdir -p "$dest/lib"
cp -a "$src"/alt/{numpy,numpy.libs,sherpa_onnx,sherpa_onnx.libs,sherpa_onnx_core*} "$dest/lib/"
cp "$asr"/{encoder-epoch-99-avg-1.int8.onnx,decoder-epoch-99-avg-1.onnx,joiner-epoch-99-avg-1.int8.onnx,tokens.txt} "$dest/"
cp "$src/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx" "$dest/speaker.onnx"
cp "$src/sherpa-onnx-pyannote-segmentation-3-0/model.onnx" "$dest/segmentation.onnx"

# Optional. Keep offline installs working when only the original ASR weights are cached.
if [[ -f "$src/gtcrn_simple.onnx" ]]; then
    echo "e77603ac0c23dac3227dd2d7135b3a585cbee2679048aecfa886657d3ae1b534  $src/gtcrn_simple.onnx" | sha256sum --check -
    cp "$src/gtcrn_simple.onnx" "$dest/"
fi
