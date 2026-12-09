#!/usr/bin/env python3
"""Record a short PulseAudio sample and test NVIDIA hosted Riva ASR.

Requires nvidia-riva-client. Use the function ID/model from the NVIDIA
model page's Python/gRPC example, not a chat-model endpoint.
"""
import argparse
import array
import getpass
import os
from pathlib import Path
import re
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key-file', type=Path, help='Read the NVIDIA API key from a local file without printing it')
    parser.add_argument('--function-id', default=os.environ.get('NVIDIA_ASR_FUNCTION_ID'))
    parser.add_argument('--model', default='', help='Model name from the NVIDIA speech API example')
    parser.add_argument('--language', default='en-US')
    parser.add_argument('--seconds', type=int, default=8)
    parser.add_argument('--device', default='alsa_input.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__hw_sofhdadsp_6__source')
    args = parser.parse_args()
    if not 1 <= args.seconds <= 30:
        parser.error('--seconds must be between 1 and 30')
    if not args.function_id:
        parser.error('Supply --function-id from the NVIDIA speech model API example.')
    try:
        import riva.client
    except ImportError:
        parser.error('Install nvidia-riva-client in your Python environment first.')
    if args.key_file:
        matches = set(re.findall(r'nvapi-[A-Za-z0-9_-]+', args.key_file.read_text()))
        if len(matches) != 1:
            parser.error('Key file must contain exactly one distinct NVIDIA API key.')
        key = matches.pop()
    else:
        key = os.environ.get('NVIDIA_API_KEY') or getpass.getpass('NVIDIA API key (hidden): ')
    if not key.strip():
        parser.error('An NVIDIA API key is required.')
    print('This sends microphone audio to NVIDIA. Trial inputs/outputs may be recorded.')
    if input('Use a non-sensitive sentence. Record and upload? [y/N] ').strip().lower() != 'y':
        return
    print('Speak now for {} seconds...'.format(args.seconds), flush=True)
    recorder = subprocess.Popen(
        ['parec', '--device=' + args.device, '--raw', '--format=s16le',
         '--rate=16000', '--channels=1'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        try:
            audio, errors = recorder.communicate(timeout=args.seconds)
        except subprocess.TimeoutExpired:
            recorder.terminate()
            audio, errors = recorder.communicate(timeout=3)
    finally:
        if recorder.poll() is None:
            recorder.kill()
            recorder.communicate()
    if errors:
        print(errors.decode(errors='replace'), file=sys.stderr)
    if len(audio) % 2:
        raise RuntimeError('Incomplete PCM sample received.')
    samples = array.array('h', audio)
    if not samples or not any(samples):
        raise RuntimeError('Microphone returned no signal. Nothing uploaded.')
    print('Captured {:.1f} seconds. Sending to NVIDIA...'.format(len(samples) / 16000))
    auth = riva.client.Auth(
        uri='grpc.nvcf.nvidia.com:443', use_ssl=True,
        metadata_args=[['authorization', 'Bearer ' + key], ['function-id', args.function_id]])
    service = riva.client.ASRService(auth)
    config = riva.client.StreamingRecognitionConfig(
        config=riva.client.RecognitionConfig(
            encoding=riva.client.AudioEncoding.LINEAR_PCM, sample_rate_hertz=16000,
            language_code=args.language, model=args.model,
            enable_automatic_punctuation=True, max_alternatives=1),
        interim_results=False)
    transcripts = []
    for response in service.streaming_response_generator(
            audio_chunks=(audio[i:i+3200] for i in range(0, len(audio), 3200)),
            streaming_config=config):
        for result in response.results:
            if result.is_final and result.alternatives:
                transcripts.append(result.alternatives[0].transcript)
    print('\nTranscript:', ' '.join(transcripts) or '(no speech recognized)')
    print('No text inserted into chat. No audio file saved locally.')


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as error:
        # Avoid dumping request metadata or credentials from API exceptions.
        print('Test failed ({}). Check microphone, endpoint access, function ID, '
              'model, and installed client version.'.format(type(error).__name__), file=sys.stderr)
        sys.exit(1)