# Before anything in s2t imports onnxruntime, which reads its telemetry switch only then (see s2t/config.py)
from s2t.config import no_telemetry

no_telemetry()
