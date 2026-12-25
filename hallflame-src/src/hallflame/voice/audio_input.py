"""Prefer the actual Windows shared-mode default input, not a legacy MME alias."""
import logging
log=logging.getLogger(__name__)


def input_options(sd,rate):
    try:
        for host in sd.query_hostapis():
            if 'wasapi' not in host['name'].casefold():
                continue
            device=host['default_input_device']
            if not isinstance(device,int) or device<0:
                continue
            info=sd.query_devices(device)
            if info['max_input_channels']<1:
                continue
            options={'device':device,'extra_settings':sd.WasapiSettings(auto_convert=True)}
            sd.check_input_settings(samplerate=rate,channels=1,dtype='int16',**options)
            log.info('Microphone backend: Windows WASAPI shared, input device %d',device)
            return options
    except (ValueError, TypeError, RuntimeError, OSError, getattr(sd, "PortAudioError", RuntimeError)) as exc:
        log.info('WASAPI input unavailable (%s); using system default',type(exc).__name__)
    log.info('Microphone backend: system default')
    return {}

def open_input_stream(sd, rate, chunk, callback):
    # Intel Smart Sound can stall when Windows converts the capture format.
    try:
        host = next(h for h in sd.query_hostapis() if 'wasapi' in h['name'].casefold())
        device = host['default_input_device']
        if device >= 0:
            info = sd.query_devices(device)
            native_rate = int(info.get('default_samplerate', 0))
            channels = min(2, info['max_input_channels'])
            if 'intel' in info['name'].casefold() and channels and native_rate == 3 * rate:
                import numpy as np
                sd.check_input_settings(device=device, samplerate=native_rate, channels=channels, dtype='float32')
                def native_callback(data, frames, timing, status):
                    # Fixed 50ms blocks: downmix, suppress DC offset, average 3:1.
                    mono = data.reshape(-1, 3, channels).mean(axis=(1, 2))
                    mono -= mono.mean()
                    pcm = np.clip(np.rint(mono * 32768), -32768, 32767).astype('<i2').tobytes()
                    callback(pcm, frames // 3, timing, status)
                stream = sd.InputStream(device=device, samplerate=native_rate, channels=channels,
                                        dtype='float32', blocksize=chunk * 3, callback=native_callback)
                log.info('Microphone backend: Windows WASAPI native, input device %d, %d Hz, %d channels',device,native_rate,channels)
                return stream
    except (StopIteration, ValueError, TypeError, RuntimeError, OSError, getattr(sd, 'PortAudioError', RuntimeError)) as exc:
        log.info('Native microphone format unavailable (%s); using shared default', type(exc).__name__)
    return sd.RawInputStream(samplerate=rate, channels=1, dtype='int16', blocksize=chunk,
                             callback=callback, **input_options(sd, rate))
