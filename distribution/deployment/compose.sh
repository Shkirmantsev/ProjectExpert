#!/usr/bin/env bash
# Linux deployment launcher. Thin wrapper: it collects probe evidence and
# applies the decision produced by `python -m pi_platform.cli inference plan`.
# The GPU is an optimisation -- an unavailable or unusable GPU degrades to the
# validated CPU profile and never aborts the deployment. A GPU that works but
# is SLOWER than the CPU baseline is also not selected.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

source ./workspace.sh
if [ "${1:-}" = gpu-install ]; then
  case "${PI_GPU_INSTALL_BACKEND:-vulkan}" in
    cuda) overlay=compose.cuda.yaml ;;
    vulkan) overlay=compose.vulkan.yaml ;;
    *) echo 'GPU must be cuda or vulkan' >&2; exit 2 ;;
  esac
  exec docker compose --env-file deployment.env -f compose.yaml -f compose.accelerator.yaml \
    -f "$overlay" pull embeddings
fi
if [[ " $* " == *" up "* ]] && [ "${PI_HOST_CA_MODE:-$(workspace_value PI_HOST_CA_MODE)}" != off ]; then
  bash ./host-trust.sh
fi
if [[ " $* " == *" up "* ]]; then
  bash ./registry-preflight.sh "${PI_ASSET_IMAGE:-$(workspace_value PI_ASSET_IMAGE)}"
fi
workspace_before "$@"

read_env() { sed -n "s/^$1=//p" deployment.env | tail -1; }

requested="${PI_ACCELERATOR:-$(read_env PI_ACCELERATOR)}"
requested="${requested:-auto}"
model="${PI_EMBEDDING_MODEL:-$(read_env PI_EMBEDDING_MODEL)}"
model="${model:-gemma}"
pinned_device="${PI_GPU_DEVICE:-$(read_env PI_GPU_DEVICE)}"
benchmark_iterations="${PI_BENCHMARK_ITERATIONS:-20}"
export PI_LLAMA_PORT="${PI_LLAMA_PORT:-$(workspace_value PI_LLAMA_PORT)}"
PI_LLAMA_PORT="${PI_LLAMA_PORT:-8769}"
if ! [[ "$PI_LLAMA_PORT" =~ ^[1-9][0-9]{0,4}$ ]] ||
   (( PI_LLAMA_PORT > 65535 || PI_LLAMA_PORT == 8770 )); then
  echo 'PI_LLAMA_PORT must be 1–65535 and must differ from control port 8770' >&2
  exit 2
fi

case "$model" in
  gemma|gemma-gguf) model=gemma ;;
  gemma-torch) ;;
  *)
    echo "PI_EMBEDDING_MODEL '$model' is not supported. Use 'gemma' (EmbeddingGemma 2 Q8_0 GGUF, the default) or 'gemma-torch'. Retired aliases (qwen, qwen-gguf, qwen3) are no longer selectable." >&2
    exit 2
    ;;
esac
case "$requested" in
  auto|cpu|vulkan|cuda) ;;
  *) echo 'PI_ACCELERATOR must be auto, cpu, vulkan or cuda' >&2; exit 2 ;;
esac

is_up=0
case " $* " in *" up "*) is_up=1 ;; esac
is_down=0
case " $* " in *" down "*) is_down=1 ;; esac

files=(-f compose.yaml)
pool_file=(-f compose.embedding-pool.yaml)
pool_marker=accelerator/embedding-pool.active
clear_pool_environment() {
  export PI_EMBED_POOL_PLAN= PI_EMBED_POOL_CPU= PI_EMBED_POOL_CUDA= PI_EMBED_POOL_VULKAN=
  export PI_EMBED_POOL_CUDA_DEVICE= PI_EMBED_POOL_VULKAN_DEVICE= PI_EMBED_POOL_THREADS=
  export PI_EMBED_POOL_VULKAN_MAIN_KEY= PI_EMBED_POOL_PRIMARY_FIT=
}

compose_and_clear_on_down() {
  local status=0
  workspace_compose --env-file deployment.env "$@" || status=$?
  if [ "$is_down" = 1 ] && [ "$status" = 0 ]; then rm -f -- "$pool_marker"; fi
  return "$status"
}

clear_pool_environment
if [ "$model" = gemma-torch ]; then
  # Native PyTorch binding: no llama.cpp sidecar, no runtime probing.
  export PI_EMBEDDING_DEVICE="${PI_EMBEDDING_DEVICE:-cpu}"
  if [ "$is_down" = 1 ]; then
    # Stopping must also reach the sidecars of an earlier sidecar deployment,
    # so the complete service topology is used for `down`.
    compose_and_clear_on_down -f compose.yaml -f compose.accelerator.yaml "${pool_file[@]}" --profile embedding-pool "$@"
    exit $?
  fi
  if [ "$is_up" = 1 ] && [ -f "$pool_marker" ]; then
    workspace_compose --env-file deployment.env "${files[@]}" "${pool_file[@]}" --profile embedding-pool stop embedding-cpu embedding-cuda embedding-vulkan
    rm -f -- "$pool_marker"
  fi
  compose_and_clear_on_down "${files[@]}" "$@"
  exit $?
fi

# The Gemma sidecar topology is the default; the backend overlay supplies the
# device (and the GPU fit budget).
files+=(-f compose.accelerator.yaml)

# ---------------------------------------------------------------------------
# Evidence helpers (portable bash; no Python required on the host).
# ---------------------------------------------------------------------------
json_escape() {
  local s=$1
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  s=${s//$'\n'/\\n}
  s=${s//$'\r'/\\r}
  s=${s//$'\t'/\\t}
  printf '%s' "$s" | tr -d '\000-\010\013\014\016-\037'
}

candidates=""
add_candidate() { # backend ok exit_code output
  local entry
  entry="{\"backend\": \"$1\", \"ok\": $2, \"exit_code\": $3, \"output\": \"$(json_escape "$4")\"}"
  if [ -n "$candidates" ]; then
    candidates="$candidates, $entry"
  else
    candidates="$entry"
  fi
}

measurements=""
add_measurement() { # backend median_ms
  local entry
  entry="\"$1\": $2"
  if [ -n "$measurements" ]; then
    measurements="$measurements, $entry"
  else
    measurements="$entry"
  fi
}

b64_encode() {
  if command -v base64 >/dev/null 2>&1; then
    base64 | tr -d '\r\n'
  elif command -v openssl >/dev/null 2>&1; then
    openssl base64 -A
  else
    echo 'No base64 encoder found. Use base64 or openssl.' >&2
    return 1
  fi
}

probe_rc=0
probe_output=""
probe_backend() { # backend
  probe_rc=0
  probe_output=$(workspace_compose --env-file deployment.env -f compose.yaml \
    -f compose.accelerator.yaml -f "compose.$1.yaml" \
    run --rm --no-deps -T embeddings --list-devices 2>&1) || probe_rc=$?
}

apply_decision() { # backend device fit_target
  export PI_ACCELERATOR="$1"
  export PI_GPU_DEVICE="$2"
  export PI_FIT_TARGET="$3"
}

# ---------------------------------------------------------------------------
# Measurement: the GPU is selected only when it is measurably faster than the
# CPU baseline. Each candidate runtime is started, measured and stopped again
# before the winner is started for real.
# ---------------------------------------------------------------------------
benchmark_backend() { # backend -> prints the median latency in ms
  local backend="$1"
  local median=""
  local candidate_output=""
  case "$backend" in
    cuda) candidate_output="$out_cuda" ;;
    vulkan) candidate_output="$out_vulkan" ;;
    cpu) candidate_output="$out_cpu" ;;
  esac
  local candidate_evidence candidate_plan candidate_device candidate_fit selected
  candidate_evidence=$(printf '%s' "{\"candidates\":[{\"backend\":\"$backend\",\"ok\":true,\"exit_code\":0,\"output\":\"$(json_escape "$candidate_output")\"}]}" | b64_encode)
  # Every helper invocation uses the complete applicable topology. A reduced
  # file set would make the running sidecars look like orphans to Compose.
  candidate_plan=$(workspace_compose --env-file deployment.env -f compose.yaml \
    -f compose.accelerator.yaml -f "compose.$backend.yaml" \
    run --rm --no-deps -T production inference plan --evidence-b64 "$candidate_evidence") || return 1
  selected=$(printf '%s\n' "$candidate_plan" | sed -n 's/^[[:space:]]*"backend":[[:space:]]*"\([^"]*\)".*$/\1/p' | head -1)
  [ "$selected" = "$backend" ] || return 1
  candidate_device=$(printf '%s\n' "$candidate_plan" | sed -n 's/^[[:space:]]*"device":[[:space:]]*"\([^"]*\)".*$/\1/p' | head -1)
  candidate_fit=$(printf '%s\n' "$candidate_plan" | sed -n 's/^[[:space:]]*"fit_target_mib":[[:space:]]*\([0-9]*\).*$/\1/p' | head -1)
  export PI_GPU_DEVICE="${candidate_device:-none}" PI_FIT_TARGET="${candidate_fit:-192}"
  workspace_compose --env-file deployment.env -f compose.yaml \
    -f compose.accelerator.yaml -f "compose.$backend.yaml" \
    up -d --wait --wait-timeout 1800 embeddings >/dev/null 2>&1 || {
      workspace_compose --env-file deployment.env -f compose.yaml \
        -f compose.accelerator.yaml -f "compose.$backend.yaml" stop embeddings >/dev/null 2>&1 || true
      return 1
    }
  median=$(workspace_compose --env-file deployment.env -f compose.yaml \
    -f compose.accelerator.yaml -f "compose.$backend.yaml" \
    run --rm --no-deps -T production \
    inference benchmark \
    --endpoint "http://embeddings:$PI_LLAMA_PORT" --iterations "$benchmark_iterations" \
    2>/dev/null \
    | sed -n 's/^[[:space:]]*"median_ms":[[:space:]]*\([0-9.]*\).*$/\1/p' | head -1)
  workspace_compose --env-file deployment.env -f compose.yaml \
    -f compose.accelerator.yaml -f "compose.$backend.yaml" \
    stop embeddings >/dev/null 2>&1 || true
  [ -n "$median" ] || return 1
  printf '%s' "$median"
}

# ---------------------------------------------------------------------------
# Non-start commands (config, logs, down, stop, ps, ...) resolve "auto" to the
# CPU profile without probing. `up` performs real backend detection.
# ---------------------------------------------------------------------------
if [ "$is_up" != 1 ]; then
  backend="$requested"
  if [ "$backend" = auto ]; then backend=cpu; fi
  files+=(-f "compose.$backend.yaml")
  if [ "$backend" = cpu ] && [ -d /dev/dri ]; then
    files+=(-f compose.ui-vulkan.yaml)
  fi
  if [ "$backend" = cpu ]; then
    apply_decision cpu none "${PI_FIT_TARGET:-192}"
  else
    apply_decision "$backend" "${PI_GPU_DEVICE:-$( [ "$backend" = cuda ] && echo CUDA0 || echo Vulkan0 )}" "${PI_FIT_TARGET:-192}"
  fi
  if [ -f "$pool_marker" ] || [ "$is_down" = 1 ]; then
    files+=("${pool_file[@]}")
    case " $* " in
      *" down "*|*" stop "*|*" logs "*|*" ps "*) files+=(--profile embedding-pool) ;;
    esac
  fi
  compose_and_clear_on_down "${files[@]}" "$@"
  exit $?
fi

# ---------------------------------------------------------------------------
# Startup: collect probe evidence per candidate backend, measure the validated
# candidates, then ask the Python policy for the decision. Candidate order
# follows cuda -> vulkan -> cpu. Cheap host hints only SKIP an expensive
# probe; they never select a backend.
# ---------------------------------------------------------------------------
targets=""
if [ "$requested" = auto ]; then
  targets="cuda vulkan cpu"
else
  # An explicit selection is validated against itself only, so a failed
  # explicit backend falls back to CPU rather than to another GPU.
  targets="$requested cpu"
fi

skip_cuda=0
skip_vulkan=0
if ! command -v nvidia-smi >/dev/null 2>&1 && [ ! -e /proc/driver/nvidia ]; then
  skip_cuda=1
fi
if [ ! -d /dev/dri ]; then
  skip_vulkan=1
fi

out_cuda=""
out_vulkan=""
out_cpu=""
fallback_rejected=""
probed_cuda=0
probed_vulkan=0
for backend in $targets; do
  skip=0
  note=""
  if [ "$requested" != "$backend" ]; then
    if [ "$backend" = cuda ] && [ "$skip_cuda" = 1 ]; then
      skip=1
      note="(probe skipped: no NVIDIA evidence on the host (no nvidia-smi, no /proc/driver/nvidia))"
    fi
    if [ "$backend" = vulkan ] && [ "$skip_vulkan" = 1 ]; then
      skip=1
      note="(probe skipped: /dev/dri is absent on the host)"
    fi
  fi
  if [ "$skip" = 1 ]; then
    add_candidate "$backend" false -1 "$note"
    if [ -n "$fallback_rejected" ]; then
      fallback_rejected="$fallback_rejected; $backend (probe skipped)"
    else
      fallback_rejected="$backend (probe skipped)"
    fi
    continue
  fi
  probe_backend "$backend"
  if [ -n "$pinned_device" ] && [ "$backend" != cpu ] && [ "$probe_rc" = 0 ]; then
    pinned_output=$(printf '%s\n' "$probe_output" | awk -v device="$pinned_device:" '$1 == device')
    if [ -n "$pinned_output" ]; then
      # Both the benchmark and final plan see precisely the requested device.
      probe_output="$pinned_output"
    else
      echo "Warning: PI_GPU_DEVICE=$pinned_device was not reported by $backend; using detected devices." >&2
    fi
  fi
  add_candidate "$backend" "$([ "$probe_rc" = 0 ] && echo true || echo false)" "$probe_rc" "$probe_output"
  if [ "$probe_rc" != 0 ]; then
    if [ -n "$fallback_rejected" ]; then
      fallback_rejected="$fallback_rejected; $backend (probe failed)"
    else
      fallback_rejected="$backend (probe failed)"
    fi
  else
    case "$backend" in
      cuda) probed_cuda=1 ;;
      vulkan) probed_vulkan=1 ;;
    esac
  fi
  case "$backend" in
    cuda) out_cuda="$probe_output" ;;
    vulkan) out_vulkan="$probe_output" ;;
    cpu) out_cpu="$probe_output" ;;
  esac
done

# Measure the validated candidates. The measurement is what decides whether a
# GPU profile is worth selecting: a GPU that works but is slower is an
# optimisation that costs time. An explicit backend selection is the
# operator's decision and is not second-guessed by a benchmark.
for backend in cuda vulkan; do
  probed=0
  case "$backend" in cuda) probed=$probed_cuda ;; vulkan) probed=$probed_vulkan ;; esac
  if [ "$probed" = 1 ]; then
    median=$(benchmark_backend "$backend" || true)
    if [ -n "$median" ]; then
      [ "$requested" != auto ] || add_measurement "$backend" "$median"
    else
      # Device enumeration does not prove that model loading/inference works.
      candidates=${candidates//\"backend\": \"$backend\", \"ok\": true/\"backend\": \"$backend\", \"ok\": false}
    fi
  fi
done
if [ "$requested" = auto ]; then
  median=$(benchmark_backend cpu || true)
  if [ -n "$median" ]; then
    add_measurement cpu "$median"
  else
    # Auto selection needs a measured CPU baseline, not just GPU enumeration.
    for backend in cuda vulkan; do
      candidates=${candidates//\"backend\": \"$backend\", \"ok\": true/\"backend\": \"$backend\", \"ok\": false}
    done
  fi
fi

evidence="{\"platform\": \"linux\", \"candidates\": [$candidates]"
[ -n "$measurements" ] && evidence="$evidence, \"measurements\": {$measurements}"
evidence="$evidence}"

b64=$(printf '%s' "$evidence" | b64_encode) || exit 2

plan_rc=0
# The decision is asked before the backend is known, so the provisional CPU
# overlay supplies the complete service topology. The plan only runs the
# production service (--no-deps), so no sidecar is started by this call.
plan=$(workspace_compose --env-file deployment.env -f compose.yaml \
  -f compose.accelerator.yaml -f compose.cpu.yaml \
  run --rm --no-deps -T production \
  inference plan --evidence-b64 "$b64") || plan_rc=$?

# Extract the decision JSON object from the container output. Compose may add
# its own lines around it, so the object is delimited rather than assumed to
# be the whole output. The CLI prints the object at column 0 and indents
# every nested brace, so the outer braces delimit the object exactly.
plan_json=$(printf '%s\n' "$plan" | sed -n '/^{/,/^}/p')

decision_backend=""
decision_device=""
decision_fit=""
if [ "$plan_rc" = 0 ] && printf '%s\n' "$plan_json" \
     | grep -Eq '^[[:space:]]*"ok":[[:space:]]*true,?[[:space:]]*$'; then
  decision_backend=$(printf '%s\n' "$plan_json" \
    | sed -n 's/^[[:space:]]*"backend":[[:space:]]*"\([^"]*\)".*$/\1/p' | head -1) || true
  decision_device=$(printf '%s\n' "$plan_json" \
    | sed -n 's/^[[:space:]]*"device":[[:space:]]*"\([^"]*\)".*$/\1/p' | head -1) || true
  decision_fit=$(printf '%s\n' "$plan_json" \
    | sed -n 's/^[[:space:]]*"fit_target_mib":[[:space:]]*\([0-9][0-9]*\).*$/\1/p' | head -1) || true
fi
case "$decision_backend" in
  cpu|vulkan|cuda) ;;
  *)
    echo 'Warning: the inference plan was unavailable or invalid; falling back to the validated CPU profile.' >&2
    decision_backend=cpu
    decision_device=""
    decision_fit=192
    ;;
esac

# The rejected candidates are reported as one pre-rendered line so the
# launcher never has to parse the nested JSON array.
rejected_text=$(printf '%s\n' "$plan_json" \
  | sed -n 's/^[[:space:]]*"rejected_text":[[:space:]]*"\(.*\)",\{0,1\}$/\1/p' | head -1) || true
if [ -z "$rejected_text" ]; then
  rejected_text="$fallback_rejected"
fi

if [ "$decision_backend" = cpu ]; then
  decision_device=""
  decision_fit="${decision_fit:-192}"
  echo "Selected inference backend: cpu (CPU profile, fit target ${decision_fit} MiB)"
else
  echo "Selected inference backend: $decision_backend (device ${decision_device:-default}, fit target ${decision_fit:-192} MiB)"
fi
if [ -n "$measurements" ]; then
  echo "Measured median latency: $measurements"
fi
if [ -n "$rejected_text" ]; then
  echo "Rejected inference candidates: $rejected_text"
else
  echo "Rejected inference candidates: none"
fi
if [ "$requested" != auto ] && [ "$requested" != "$decision_backend" ]; then
  echo "Warning: explicit PI_ACCELERATOR=$requested failed to validate; falling back to the validated CPU profile." >&2
fi

apply_decision "$decision_backend" "${decision_device:-none}" "${decision_fit:-192}"
files+=(-f "compose.$decision_backend.yaml")
if [ "$decision_backend" = cpu ] && [ -d /dev/dri ]; then
  files+=(-f compose.ui-vulkan.yaml)
fi

# Independent CUDA and integrated Vulkan require positive identification.
# Never interpret a NVIDIA Vulkan view as a second physical GPU.
pool_workers=()
if [ "$requested" = auto ] && [ "${PI_EMBED_MULTI_BACKEND:-$(read_env PI_EMBED_MULTI_BACKEND)}" != 0 ] &&
   [ "${PI_SIDECAR_LLAMA_AUTH:-$(read_env PI_SIDECAR_LLAMA_AUTH)}" != none ] &&
   [ "${PI_EMBED_BATCHING:-$(read_env PI_EMBED_BATCHING)}" != 0 ]; then
  cuda_device=""
  vulkan_device=""
  if [ "$probed_cuda" = 1 ]; then
    cuda_device=$(printf '%s\n' "$out_cuda" | sed -nE 's/^[[:space:]]*(CUDA[0-9]+):.*NVIDIA.*/\1/p' | head -1)
  fi
  if [ "$probed_vulkan" = 1 ]; then
    vulkan_device=$(printf '%s\n' "$out_vulkan" | awk '
      $1 ~ /^Vulkan[0-9]+:$/ && tolower($0) !~ /nvidia|lavapipe|llvmpipe|swiftshader|softpipe|software/ &&
      tolower($0) ~ /intel|amd|radeon/ && tolower($0) ~ /integrated_gpu|integrated gpu/ {
        sub(/:$/, "", $1); print $1; exit
      }')
  fi
  case "$decision_backend" in
    cpu) PI_EMBED_POOL_CPU=primary ;;
    cuda) PI_EMBED_POOL_CUDA=primary; cuda_device="$decision_device" ;;
    vulkan)
      PI_EMBED_POOL_VULKAN=primary
      # Only use CUDA beside a primary Vulkan device proven independent.
      if [ "$decision_device" != "$vulkan_device" ]; then cuda_device=""; fi
      vulkan_device="$decision_device"
      ;;
  esac
  if [ "$decision_backend" != cpu ]; then
    PI_EMBED_POOL_CPU="http://embedding-cpu:$PI_LLAMA_PORT"
    pool_workers+=(embedding-cpu)
  fi
  if [ "$decision_backend" != cuda ] && [ -n "$cuda_device" ]; then
    PI_EMBED_POOL_CUDA="http://embedding-cuda:$PI_LLAMA_PORT"
    export PI_EMBED_POOL_CUDA_DEVICE="$cuda_device"
    pool_workers+=(embedding-cuda)
  fi
  if [ "$decision_backend" != vulkan ] && [ -n "$vulkan_device" ]; then
    PI_EMBED_POOL_VULKAN="http://embedding-vulkan:$PI_LLAMA_PORT"
    export PI_EMBED_POOL_VULKAN_DEVICE="$vulkan_device"
    pool_workers+=(embedding-vulkan)
  fi
  if [ "${#pool_workers[@]}" -gt 0 ]; then
    PI_EMBED_POOL_PLAN="linux:$decision_backend:$cuda_device:$vulkan_device"
  fi
fi

if [ -n "$PI_EMBED_POOL_PLAN" ] || [ -f "$pool_marker" ]; then
  files+=("${pool_file[@]}")
  for worker in embedding-cpu embedding-cuda embedding-vulkan; do
    if [[ " ${pool_workers[*]} " != *" $worker "* ]] && [ -f "$pool_marker" ]; then
      workspace_compose --env-file deployment.env "${files[@]}" stop "$worker" >/dev/null 2>&1 || true
    fi
  done
  if [ -n "$PI_EMBED_POOL_PLAN" ]; then
    processors=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)
    if ! [[ "$processors" =~ ^[1-9][0-9]*$ ]]; then processors=4; fi
    threads=$(( (processors + 3) / 4 ))
    if [ "$threads" -gt 8 ]; then threads=8; fi
    export PI_EMBED_POOL_THREADS="$threads"
    mkdir -p accelerator
    if workspace_compose --env-file deployment.env "${files[@]}" up -d --pull never "${pool_workers[@]}" >/dev/null; then
      : > "$pool_marker"
    else
      echo 'Warning: optional document worker startup failed; continuing with the primary.' >&2
      workspace_compose --env-file deployment.env "${files[@]}" stop "${pool_workers[@]}" >/dev/null ||
        echo 'Warning: optional workers could not be stopped; retry with platform-stop if needed.' >&2
      rm -f -- "$pool_marker"
      clear_pool_environment
    fi
  else
    rm -f -- "$pool_marker"
  fi
fi
workspace_compose --env-file deployment.env "${files[@]}" "$@"
