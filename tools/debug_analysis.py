from pathlib import Path
from zena_mode.analysis import analyze_and_write_report

# security.validate_path went away with security.py (c61717af, 2026-02-09).
p = Path("debug_sample.py")
p.write_text("""import subprocess\ndef foo():\n    eval('1+1')\n""")
print(analyze_and_write_report([str(p)], job_id="dbg"))
