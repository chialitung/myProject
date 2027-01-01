"""Isolated post-meeting GTCRN worker. Write only to the caller's temporary file."""
import hashlib
import sys
import wave

import numpy as np
import sherpa_onnx as sherpa


def run(source, target):
    with open('gtcrn_simple.onnx', 'rb') as weights:
        if hashlib.file_digest(weights, 'sha256').hexdigest() != 'e77603ac0c23dac3227dd2d7135b3a585cbee2679048aecfa886657d3ae1b534':
            raise ValueError('Unexpected model')
    model = sherpa.OfflineSpeechDenoiserModelConfig(
        gtcrn=sherpa.OfflineSpeechDenoiserGtcrnModelConfig(model='gtcrn_simple.onnx'),
        provider='cpu', num_threads=1)
    config = sherpa.OnlineSpeechDenoiserConfig(model=model)
    if not config.validate():
        raise ValueError('Invalid GTCRN configuration')
    engine = sherpa.OnlineSpeechDenoiser(config)
    with wave.open(source) as src, wave.open(target, 'wb') as dst:
        if src.getparams()[:3] != (1, 2, 16000) or not src.getnframes():
            raise ValueError('Invalid WAV')
        dst.setparams(src.getparams())
        while True:
            data = src.readframes(16000 * 4)
            block = engine.run(np.frombuffer(data, '<i2').astype('f') / 32768, 16000) if data else engine.flush()
            pcm = np.asarray(block.samples, dtype='f')
            if not np.isfinite(pcm).all():
                raise ValueError('Invalid audio')
            dst.writeframesraw(np.clip(np.rint(pcm * 32768), -32768, 32767).astype('<i2').tobytes())
            if not data:
                break
            print(src.tell(), flush=True)
        if dst.tell() != src.getnframes():
            raise ValueError('Unexpected audio length')


if __name__ == '__main__':
    run(*sys.argv[1:])
