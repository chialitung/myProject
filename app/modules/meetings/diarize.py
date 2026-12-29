"""Short-lived offline diarization process. Only sample positions and anonymous IDs leave it."""
import json
import sys
import wave
from collections import defaultdict

import numpy as np
import sherpa_onnx as s

RATE = 16000


def segments(path):
    emb = s.SpeakerEmbeddingExtractorConfig(model='speaker.onnx', num_threads=2)
    extractor = s.SpeakerEmbeddingExtractor(emb)
    diarizer = s.OfflineSpeakerDiarization(s.OfflineSpeakerDiarizationConfig(
        segmentation=s.OfflineSpeakerSegmentationModelConfig(
            pyannote=s.OfflineSpeakerSegmentationPyannoteModelConfig(model='segmentation.onnx'),
            num_threads=2),
        embedding=emb, clustering=s.FastClusteringConfig(num_clusters=-1, threshold=0.5)))
    centers = {}
    with wave.open(path) as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (RATE, 1, 2):
            raise ValueError('Unexpected audio format')
        while audio.tell() < audio.getnframes():
            offset = audio.tell()
            pcm = np.frombuffer(audio.readframes(120 * RATE), '<i2').astype('f') / 32768
            if len(pcm) < RATE // 2:
                break
            rows = diarizer.process(pcm).sort_by_start_time()
            groups = defaultdict(list)
            for row in rows:
                a, b = max(0, round(row.start*RATE)), min(len(pcm), round(row.end*RATE))
                if b > a:
                    groups[row.speaker].append((a, b))
            # Local cluster IDs restart in each window. Match by voice, never by index.
            mapping = {}
            for label, spans in sorted(groups.items(), key=lambda pair: -sum(b-a for a,b in pair[1])):
                stream = extractor.create_stream()
                for a, b in sorted(spans, key=lambda t: t[0]-t[1])[:3]:
                    stream.accept_waveform(RATE, pcm[a:min(b, a+6*RATE)])
                stream.input_finished()
                if not extractor.is_ready(stream):
                    continue
                vector = np.array(extractor.compute(stream))
                vector /= max(1e-9, np.linalg.norm(vector))
                score, identity = max(((float(vector @ c), i) for i,c in centers.items()
                                       if i not in mapping.values()), default=(-1, 0))
                if score < 0.45:
                    identity = len(centers)+1
                    centers[identity] = vector
                mapping[label] = identity
            result = sorted((offset+a, offset+b, mapping[k]) for k in mapping for a,b in groups[k])
            print(json.dumps([audio.tell(), result]), flush=True)


if __name__ == '__main__':
    segments(sys.argv[1])
