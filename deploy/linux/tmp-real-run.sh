#!/bin/bash
# Temporary: plan S1, "The real run". Never merged.
set -u
UV=$1; NODE=$2; D=/var/lib/my_site; IP=100.64.0.9; FAIL=0
say() { echo "RESULT $1: $2"; }
ok() { if eval "$2" >/tmp/out 2>&1; then say "$1" ok; else say "$1" "FAILED $(tail -c 400 /tmp/out | tr '\n' ' ')"; FAIL=1; fi; }
no() { if eval "$2" >/tmp/out 2>&1; then say "$1" "FAILED: it was allowed"; FAIL=1; else say "$1" "ok, refused: $(tail -n 1 /tmp/out | cut -c1-140)"; fi; }

# --- users, folders (spec c4) ---
for g in mysite mysite-research mysite-llm mysite-operator mysite-deploy; do groupadd --system $g; done
useradd --system -M -d /nonexistent -s /usr/sbin/nologin -g mysite -G mysite-research,mysite-llm,mysite-operator mysite
useradd --system -M -d /nonexistent -s /usr/sbin/nologin -g mysite-research mysite-research
useradd --system -M -d /nonexistent -s /usr/sbin/nologin -g mysite-deploy mysite-deploy
install -d -o root -g root -m 0751 $D
for f in cache direction htf htf-budget quarantine llm_onboarding attention logs archive perp backups workspaces lists portfolio; do install -d -o mysite -g mysite -m 2750 $D/$f; done
install -d -o mysite -g mysite -m 2751 $D/state
for f in research state/research; do install -d -o mysite -g mysite-research -m 2770 $D/$f; done
install -d -o mysite -g mysite-research -m 2750 $D/lake $D/lake/tmp
install -o mysite -g mysite-research -m 0660 /dev/null $D/state/research/experiments.sqlite3
install -d -o mysite-research -g mysite-research -m 0750 $D/lake/tmp/research-worker
for f in cache/pair_trading cache/attention cache/attention/onboarding cache/_state; do install -d -o mysite -g mysite -m 2750 $D/$f; done
install -o mysite -g mysite -m 0644 /dev/null $D/state/system_toggles.json; echo '{}' > $D/state/system_toggles.json

# --- programs ---
export UV_PYTHON_INSTALL_DIR=/opt/mysite-python SCREENER_DUCKDB_EXTENSIONS=/opt/mysite-duckdb
install -d -m 0755 /opt/mysite-python /opt/mysite-duckdb
cp -a "$PWD" /opt/my_site; cd /opt/my_site; rm -rf api/.venv
$UV sync --project api --frozen --managed-python -q
api/.venv/bin/python -m api.scripts.install_duckdb_extensions
npm install -g pnpm@10 >/dev/null 2>&1; [ -x /usr/bin/node ] || ln -s "$NODE" /usr/bin/node
(cd web && pnpm install --frozen-lockfile --silent && NEXT_PUBLIC_API_BASE_URL=http://$IP:8000 pnpm build) > /tmp/build 2>&1 || tail -30 /tmp/build
chown -R mysite-deploy:mysite-deploy /opt/my_site /opt/mysite-python /opt/mysite-duckdb; chmod -R go+rX /opt/my_site /opt/mysite-python /opt/mysite-duckdb
install -d -o mysite-deploy -g mysite -m 2775 web/.next/cache
git config --system --add safe.directory /opt/my_site

# --- a made-up Tailscale ---
ip link add tailscale0 type dummy; ip addr add $IP/32 dev tailscale0; ip link set tailscale0 up
printf '#!/bin/sh\necho %s\n' $IP > /usr/bin/tailscale; chmod 755 /usr/bin/tailscale
printf '[Unit]\n[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/bin/true\n' > /etc/systemd/system/tailscaled.service
cp deploy/systemd/* /etc/systemd/system/
for u in mysite-api mysite-web; do mkdir -p /etc/systemd/system/$u.service.d
printf '[Service]\nEnvironment=MYSITE_TS_IP=%s\nEnvironment=SCREENER_CORS_ORIGINS=http://%s:3000\nEnvironment=SCREENER_REFRESH_WORKER=0\n' $IP $IP > /etc/systemd/system/$u.service.d/10-host.conf; done
systemctl daemon-reload

# --- API and web ---
systemctl start mysite-api mysite-web
for i in $(seq 40); do curl -sf http://$IP:8000/api/health >/dev/null && curl -sf -o /dev/null http://$IP:3000/ && break; sleep 3; done
ok "api answers" "curl -sf http://$IP:8000/api/health"
ok "web answers" "curl -sf -o /dev/null http://$IP:3000/system"
ok "both run as mysite" "[ \$(ps -o user= -p \$(systemctl show -p MainPID --value mysite-api) | xargs) = mysite ] && [ \$(ps -o user= -p \$(systemctl show -p MainPID --value mysite-web) | xargs) = mysite ]"
ok "nothing listens elsewhere" "! ss -ltnp | grep -E ':(3000|8000) ' | grep -v $IP"
say "python" "$(readlink -f api/.venv/bin/python)"
say "api memory" "$(systemctl show -p MemoryCurrent --value mysite-api)"
systemctl --no-pager status mysite-api mysite-web | tail -40
journalctl -u mysite-api --no-pager | grep -iE "error|denied|read-only|warning" | head -20

# --- inside a program's own settings ---
inside() { # unit, command
  local u=$1; shift; local p=(); while IFS= read -r l; do case "$l" in
    ''|\#*|\[*|Description=*|After=*|Wants=*|WantedBy=*|Type=*|ExecStart=*|ExecStartPre=*|Restart=*|RestartSec=*|TimeoutStartSec=*|KillSignal=*|Slice=*) ;;
    *) p+=(-p "$l");; esac; done < /etc/systemd/system/$u.service
  systemd-run --quiet --wait --pipe --collect "${p[@]}" "$@"; }
PY=/opt/my_site/api/.venv/bin/python
ok "python prefix inside" "inside mysite-api $PY -c 'import sys; assert sys.base_prefix.startswith(\"/opt/mysite-python\"), sys.base_prefix'"
write() { # unit, folder, wanted
  $3 "$1 writes $2" "inside $1 /bin/sh -c 'touch $2/.probe && rm $2/.probe'"; }
for f in $D/cache $D/state $D/lake $D/lists; do write mysite-api $f ok; done
for f in $D/cache/pair_trading; do write mysite-pair-collector $f ok; write mysite-pair-archive $f ok; done
for f in $D/state $D/cache $D/llm_onboarding /opt/my_site; do write mysite-pair-collector $f no; done
for f in $D/llm_onboarding $D/cache/attention/onboarding; do write mysite-narrative-bot $f ok; done
for f in $D/state $D/cache/attention /opt/my_site; do write mysite-narrative-bot $f no; done
for f in $D/cache/attention $D/cache/_state; do write mysite-collector $f ok; done
for f in $D/state $D/attention; do write mysite-collector $f no; done
for f in $D/state/research $D/research $D/lake/tmp/research-worker; do write mysite-research-worker $f ok; done
for f in $D/lake $D/state $D /opt/my_site; do write mysite-research-worker $f no; done
write mysite-web /opt/my_site/web/.next/cache ok; write mysite-web /opt/my_site/web no
no "web sees the data" "inside mysite-web /bin/ls $D"
no "worker sees supervisor.sqlite3" "inside mysite-research-worker /bin/cat $D/state/supervisor.sqlite3"
no "worker sees the cache" "inside mysite-research-worker /bin/ls $D/cache"
no "worker reaches the internet" "inside mysite-research-worker $PY -c 'import urllib.request; urllib.request.urlopen(\"https://api.github.com\", timeout=8)'"
no "collector may listen" "inside mysite-pair-collector $PY -c 'import socket; s=socket.socket(); s.bind((\"127.0.0.1\", 8123))'"
ok "collector may ask (DNS and HTTPS to GitHub)" "inside mysite-pair-collector $PY -c 'import httpx; assert httpx.get(\"https://api.github.com\", timeout=15).status_code < 500'"
ok "archive knows its version" "inside mysite-pair-archive $PY -c 'import sys; sys.path.insert(0, \"api/scripts\"); from pathlib import Path; import pair_trading_archive_supply as a; v=a._git_commit(Path(\"/opt/my_site\")); assert v and len(v)==40, v'"
ok "api loads the lake's extensions" "inside mysite-api $PY -c 'from api.data import catalog_store as c; c._open(threads=1, memory_limit=\"256MB\").close()'"

# --- the worker ---
Q="inside mysite-api $PY -m api.scripts.research_worker"
ok "api puts a job in the queue" "$Q enqueue canary_selftest"
systemctl start mysite-research-worker; sleep 25
ok "switch off: job waits" "$Q status | tee /tmp/st | grep -q '\"queued\": 1'"; cat /tmp/st
echo '{"mysite_research_worker": true}' > $D/state/system_toggles.json; systemctl restart mysite-research-worker
for i in $(seq 40); do $Q status > /tmp/st 2>&1; grep -qE '"(done|failed)": [1-9]' /tmp/st && break; sleep 3; done
ok "switch on: selftest done" "grep -q '\"done\": 1' /tmp/st"; cat /tmp/st
ls -la $D/state/research; journalctl -u mysite-research-worker --no-pager | tail -15
ok "a lake made by the api" "inside mysite-api $PY -c 'import pandas as pd
from api.data import catalog_store as c
t=pd.date_range(\"2026-12-01\", periods=5, freq=\"1h\", tz=\"UTC\")
c.append_batch(\"raw_exchange\", pd.DataFrame({\"series_id\":\"ohlcv:selftest:BTC:1h:close\",\"event_ts_utc\":t,\"value\":pd.array([1.0]*5,dtype=\"Float64\"),\"quality_flag\":\"ok\"}), knowledge_ts_utc=None, source_version_base=\"selftest@1#0000000000000000\", run_meta={\"dataset_id\":\"lake_selftest\"})'"
ok "api asks for a count of the lake" "$Q enqueue lake_probe"
for i in $(seq 20); do $Q status > /tmp/st 2>&1; grep -qE '"done": 2|"failed": [1-9]' /tmp/st && break; sleep 3; done
say "worker reads a lake that nobody has open" "$(grep -oE '"(done|failed)": [0-9]' /tmp/st | tr '\n' ' ')"
runuser -u mysite -- $PY -c 'import sqlite3,time
c=sqlite3.connect("/var/lib/my_site/lake/catalog.sqlite3"); c.execute("SELECT count(*) FROM sqlite_master").fetchone(); time.sleep(60)' & sleep 3
ls -la $D/lake; $Q enqueue lake_probe; sleep 15; $Q status > /tmp/st
say "worker reads a lake that the api keeps open" "$(grep -oE '"(done|failed)": [0-9]' /tmp/st | tr '\n' ' ')"; journalctl -u mysite-research-worker --no-pager | tail -4
ok "api still writes the lake beside it" "inside mysite-api $PY -c 'import pandas as pd
from api.data import catalog_store as c
t=pd.date_range(\"2026-12-02\", periods=5, freq=\"1h\", tz=\"UTC\")
c.append_batch(\"raw_exchange\", pd.DataFrame({\"series_id\":\"ohlcv:selftest:BTC:1h:close\",\"event_ts_utc\":t,\"value\":pd.array([1.0]*5,dtype=\"Float64\"),\"quality_flag\":\"ok\"}), knowledge_ts_utc=None, source_version_base=\"selftest@1#0000000000000001\", run_meta={\"dataset_id\":\"lake_selftest\"})'"
systemctl stop mysite-research-worker; say "worker stopped" "$(systemctl show -p Result --value mysite-research-worker)"

# --- too much memory ---
systemd-run --wait --unit=greedy --slice=research-batch.slice -p MemorySwapMax=0 $PY -c 'x=[bytearray(100_000_000) for _ in range(60)]' >/tmp/out 2>&1; say "greedy job ended with" "$? $(grep -iE 'result|peak' /tmp/out | tr '\n' ' ') $(systemctl show -p Result --value greedy)"
ok "api lives on" "curl -sf http://$IP:8000/api/health"

# --- without keys: their own words ---
for u in mysite-narrative-bot; do systemctl start $u; sleep 12; journalctl -u $u --no-pager | grep -v systemd | tail -3; systemctl stop $u; done
ok "the api restarted never" "[ \$(systemctl show -p NRestarts --value mysite-api) = 0 ]"
exit $FAIL
