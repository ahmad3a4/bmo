"""What all parts of the agent share: the settings from config.json, and BMO's states."""
from bmo.config import load_config

CFG = load_config()     # one dict for everyone, so a changed setting counts everywhere


class S:
    IDLE     = "idle"
    LISTEN   = "listen"
    THINK    = "think"
    SPEAK    = "speak"
    WARMUP   = "warmup"
    ERROR    = "error"
