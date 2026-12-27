import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

TOPO_DIR = Path(os.environ.get("TOPO_DIR", BASE_DIR / "topos")).expanduser()

ENTERPRISE_NETWORK = os.environ.get("ENTERPRISE_NETWORK", "enterprise6:enterprise6")

LIVE_STATE_FILE = Path(os.environ.get("LIVE_STATE_FILE", "/tmp/mininet_live.json"))
LIVE_STALE_SECONDS = float(os.environ.get("LIVE_STALE_SECONDS", "5"))

AGENT_SOCKET = Path(os.environ.get("AGENT_SOCKET", "/run/netlab/agent.sock"))

DB_PATH = Path(os.environ.get("DB_PATH", Path.home() / ".netadmin" / "netadmin.db")).expanduser()

INTENT_PARSER = os.environ.get("INTENT_PARSER", "llm")
NLU_MIN_CONFIDENCE = float(os.environ.get("NLU_MIN_CONFIDENCE", "0.6"))
NLU_DIR = Path(os.environ.get("NLU_DIR", Path.home() / ".netadmin" / "nlu")).expanduser()

ASSURANCE_INTERVAL = float(os.environ.get("ASSURANCE_INTERVAL", "30"))
ASSURANCE_AUTO_FIX = os.environ.get("ASSURANCE_AUTO_FIX", "1") != "0"
ASSURANCE_CONFIRM = int(os.environ.get("ASSURANCE_CONFIRM", "2"))
ASSURANCE_MAX_FIXES = int(os.environ.get("ASSURANCE_MAX_FIXES", "3"))
ASSURANCE_WINDOW = float(os.environ.get("ASSURANCE_WINDOW", "600"))

ASSURANCE_VERIFY_INTERVAL = float(os.environ.get("ASSURANCE_VERIFY_INTERVAL", "120"))
REDEPLOY_INTERVAL = float(os.environ.get("REDEPLOY_INTERVAL", "5"))

APPROVAL_REQUIRED = os.environ.get("APPROVAL_REQUIRED", "1") != "0"
APPROVAL_ALLOW_SELF = os.environ.get("APPROVAL_ALLOW_SELF", "0") != "0"

AUTO_ROLLBACK = os.environ.get("AUTO_ROLLBACK", "1") != "0"

SDWAN_INTERVAL = float(os.environ.get("SDWAN_INTERVAL", "5"))
TRUNK_PRUNING = os.environ.get("TRUNK_PRUNING", "1") != "0"
SDWAN_PROBES = int(os.environ.get("SDWAN_PROBES", "10"))
SDWAN_CONFIRM = int(os.environ.get("SDWAN_CONFIRM", "2"))
SDWAN_RECOVER = int(os.environ.get("SDWAN_RECOVER", "3"))
SDWAN_HOLD = float(os.environ.get("SDWAN_HOLD", "60"))
SDWAN_WINDOW = int(os.environ.get("SDWAN_WINDOW", "12"))
SDWAN_FLAP_MAX = int(os.environ.get("SDWAN_FLAP_MAX", "2"))
SDWAN_FLAP_WINDOW = float(os.environ.get("SDWAN_FLAP_WINDOW", "600"))

HEALTH_INTERVAL = float(os.environ.get("HEALTH_INTERVAL", "30"))
HEALTH_PROBES = int(os.environ.get("HEALTH_PROBES", "5"))
HEALTH_MAX_PAIRS = int(os.environ.get("HEALTH_MAX_PAIRS", "12"))
HEALTH_LINK_MBPS = float(os.environ.get("HEALTH_LINK_MBPS", "0"))
HEALTH_KEEP_HOURS = float(os.environ.get("HEALTH_KEEP_HOURS", "24"))
HEALTH_FLAP_MINUTES = float(os.environ.get("HEALTH_FLAP_MINUTES", "15"))
HEALTH_FLOW_INTERVAL = float(os.environ.get("HEALTH_FLOW_INTERVAL", "300"))

TRAFFIC_INTERVAL = float(os.environ.get("TRAFFIC_INTERVAL", "30"))
TRAFFIC_KEEP_HOURS = float(os.environ.get("TRAFFIC_KEEP_HOURS", "72"))
AI_INTERVAL = float(os.environ.get("AI_INTERVAL", "60"))
LLM_WARM_INTERVAL = float(os.environ.get("LLM_WARM_INTERVAL", "15"))
