"""
Which voice speaks a transmission: every sector's controller and every aircraft has its own,
stable voice (config.TTS_VOICES). Used wherever text is read aloud.
"""
import zlib
import config
import sectors as S

def voice_for(role: str | None, station: str | None = None, freq: str | None = None) -> str:
    """
    The voice name (a key of config.TTS_VOICES) for a speaker.
      role "controller": the voice of the sector working `freq` - the key is the sector's "name"
      role "pilot": the voice set for the callsign in config.TTS_PILOT_VOICE_OVERRIDES, otherwise
                     a voice from config.TTS_PILOT_VOICES, chosen by the callsign `station`
                         (always the same one for the same aircraft)
      anything else, or nothing found: "default"
    """
    if role == "controller":
        sector = S.by_frequency(freq) if freq else None
        if sector and sector["name"] in config.TTS_VOICES:
            return sector["name"]
        return "default"
    if role == "pilot" and station:
        fixed = getattr(config, "TTS_PILOT_VOICE_OVERRIDES", {}).get(station.upper())
        if fixed in config.TTS_VOICES:
            return fixed
    if role == "pilot" and station and config.TTS_PILOT_VOICES:
        pool = config.TTS_PILOT_VOICES
        return pool[zlib.crc32(station.upper().encode()) % len(pool)]
    return "default"