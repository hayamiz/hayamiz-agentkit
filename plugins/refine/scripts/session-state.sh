#!/usr/bin/env bash
# session-state.sh — deterministic bookkeeping for /refine-loop sessions
# (the `refine` plugin): usage ledger, round wall-clock stamps, totals, limit
# checks, anonymized proposal copies, and process-log appends.
#
# bash + awk only (no jq, no python); no bash 4+ features, so it runs on the
# stock bash of macOS as well as Linux. The facilitator passes every limit as
# a flag (taken from the session.json it wrote), so this script never parses
# JSON. File formats: skills/refine-loop/outputs.md.
#
# Usage:
#   session-state.sh record <dir> <round> <phase> <agent> <tokens> <duration_ms>
#                           [estimated|halted|cumulative] [--since EPOCH]
#                           [--budget T] [--overhead R]
#   session-state.sh round  <dir> <NN> start|end
#   session-state.sh totals <dir> [--overhead R] [--since EPOCH]
#   session-state.sh check  <dir> [--round-cap N] [--rounds N] [--budget T]
#                           [--deadline EPOCH] [--r1-tokens T] [--r1-secs S]
#                           [--fin-tokens T] [--fin-secs S] [--overhead R]
#                           [--since EPOCH]
#   session-state.sh anon   <dir> <NN> [--seed N]
#   session-state.sh log    <dir> <NN> --kind K [--delta D] [--new-ideas N]
#                           [--note TEXT]... [--overhead R]
#   session-state.sh log    <dir> resume --invocation N [--note TEXT]...
#   session-state.sh log    <dir> stop --reason TEXT [--note TEXT]... [--overhead R]
#
# <round> is a round number (3, 03 and r03 are the same), 0 for setup
# (model preflight) or F for finalization. Token values accept 1500000,
# 1,500,000, 1.5M or 800k. --since limits rounds/budget to the current
# invocation (its start epoch); estimates always use the whole session.
#
# record flags: `estimated` is a provisional row (no usage seen yet);
# `halted` is an estimate for an agent lost in a halt (never superseded);
# `cumulative` stores a resumed agent's cumulative report as the delta over
# its measured rows since --since (required with cumulative). With --budget,
# record also prints budget_exceeded=yes|no.
#
# Usage rows that count: a provisional `estimated` row is ignored once the
# same round/phase/agent has a measured row, or once a later cumulative row
# for the same round/agent covers it. usage.tsv itself is append-only.
#
# Exit codes:
#   0 success   2 usage/error   3 round state conflict   4 missing input file

set -euo pipefail

PROG=${0##*/}
TAB=$(printf '\t')
MARKER='<!-- /timeline -->'

die()  { printf '%s: %s\n' "$PROG" "$*" >&2; exit 2; }
warn() { printf '%s: warning: %s\n' "$PROG" "$*" >&2; }

usage() {
  awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$0"
}

# _round <value> -> NN, 00 (setup) or F (finalization)
_round() {
  local r=${1#[rR]}
  case $r in
    F|f) printf 'F' ;;
    ''|*[!0-9]*) die "bad round: '$1' (want NN, 0 or F)" ;;
    *) printf '%02d' "$((10#$r))" ;;
  esac
}

# _num <value> <label> -> non-negative integer; accepts 1,500,000 / 1.5M / 800k
_num() {
  local v
  v=$(printf '%s\n' "$1" | awk '{
        v = $0; gsub(/[,_ ]/, "", v); m = 1
        if (v ~ /[kK]$/)      { m = 1000;    sub(/[kK]$/, "", v) }
        else if (v ~ /[mM]$/) { m = 1000000; sub(/[mM]$/, "", v) }
        if (v !~ /^[0-9]+(\.[0-9]+)?$/) { print "bad"; exit }
        printf "%.0f\n", v * m }')
  [ "$v" != bad ] || die "$2: not a number: '$1'"
  printf '%s' "$v"
}

# _ratio <value> <label> -> decimal such as 0.15
_ratio() {
  printf '%s' "$1" | grep -Eq '^[0-9]+(\.[0-9]+)?$' || die "$2: not a decimal: '$1'"
  printf '%s' "$1"
}

# _val <flag> <remaining-arg-count>: a flag must be followed by a value
_val() { [ "$2" -ge 2 ] || die "$1 needs a value"; }

_fmt_epoch() {
  case ${1:-} in ''|-|*[!0-9]*) printf '%s' "${1:--}"; return ;; esac
  date -d "@$1" '+%F %T' 2>/dev/null || date -r "$1" '+%F %T' 2>/dev/null || printf '%s' "$1"
}

# _init <dir>: the session dir must exist; create the TSV ledgers if missing
_init() {
  [ -d "$1" ] || die "session directory not found: $1"
  [ -f "$1/usage.tsv" ] ||
    printf 'ts\tround\tphase\tagent\ttokens\tduration_ms\tnote\n' > "$1/usage.tsv"
  [ -f "$1/rounds.tsv" ] ||
    printf 'round\tstart\tend\n' > "$1/rounds.tsv"
}

# _effective <usage.tsv>: the header plus the rows that count (see the
# header comment). Feeds totals / check / log / record --budget.
_effective() {
  awk -F'\t' '
    NR == FNR {
      if (FNR > 1 && $7 != "estimated") {
        measured[$2 SUBSEP $3 SUBSEP $4] = 1
        k = $2 SUBSEP $4
        if ($7 ~ /^cumulative:/ && (!(k in cum) || $1 + 0 > cum[k])) cum[k] = $1 + 0
      }
      next
    }
    FNR == 1 { print; next }
    $7 == "estimated" && (($2 SUBSEP $3 SUBSEP $4) in measured) { next }
    $7 == "estimated" && (($2 SUBSEP $4) in cum) && cum[$2 SUBSEP $4] >= $1 + 0 { next }
    { print }' "$1" "$1"
}

# ---------------------------------------------------------------- record
cmd_record() {
  local dir="" r="" ph="" ag="" tk="" dm="" flag="" n=0 since="" budget=0 oh=0.15
  local round phase agent tokens ms note=- prev used
  while [ $# -gt 0 ]; do
    case $1 in
      --since|--budget|--overhead)
        _val "$1" $#
        case $1 in
          --since)    since=$(_num "$2" --since) ;;
          --budget)   budget=$(_num "$2" --budget) ;;
          --overhead) oh=$(_ratio "$2" --overhead) ;;
        esac
        shift 2 ;;
      --*) die "record: unknown flag $1" ;;
      *)
        n=$((n + 1))
        case $n in
          1) dir=$1 ;; 2) r=$1 ;; 3) ph=$1 ;; 4) ag=$1 ;; 5) tk=$1 ;; 6) dm=$1 ;; 7) flag=$1 ;;
          *) die "record: too many arguments" ;;
        esac
        shift ;;
    esac
  done
  [ "$n" -ge 6 ] || die "record: want <dir> <round> <phase> <agent> <tokens> <duration_ms> [estimated|halted|cumulative] [--since EPOCH] [--budget T]"
  round=$(_round "$r")
  phase=$(printf '%s' "$ph" | tr '\t\n' '  ')
  agent=$(printf '%s' "$ag" | tr '\t\n' '  ')
  tokens=$(_num "$tk" tokens)
  ms=$(_num "$dm" duration_ms)
  _init "$dir"
  case $flag in
    '') ;;
    estimated) note=estimated ;;
    halted) note="estimated halted" ;;
    cumulative)
      [ -n "$since" ] || die "record: cumulative needs --since <invocation since_epoch>"
      # a resumed agent reports cumulative usage: store the delta over its
      # measured rows in this invocation (provisional estimates excluded)
      prev=$(awk -F'\t' -v a="$agent" -v s="$since" \
               'NR > 1 && $4 == a && $1 + 0 >= s && $7 !~ /^estimated/ { t += $5 } END { printf "%.0f", t }' "$dir/usage.tsv")
      note="cumulative:$tokens"
      if [ "$tokens" -lt "$prev" ]; then
        warn "cumulative $tokens < already recorded $prev for '$agent' since $since; recording 0"
        tokens=0
      else
        tokens=$((tokens - prev))
      fi
      ;;
    *) die "record: flag must be 'estimated', 'halted' or 'cumulative', got '$flag'" ;;
  esac
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$(date +%s)" "$round" "$phase" "$agent" "$tokens" "$ms" "$note" >> "$dir/usage.tsv"
  if [ "$note" = - ]; then
    echo "recorded round=$round agent=$agent tokens=$tokens"
  else
    echo "recorded round=$round agent=$agent tokens=$tokens note=$note"
  fi
  if [ "$budget" -gt 0 ]; then
    used=$(_effective "$dir/usage.tsv" | awk -F'\t' -v s="${since:-0}" -v oh="$oh" \
             'NR > 1 && $1 + 0 >= s { t += $5 } END { x = t * (1 + oh); printf "%.0f", (x == int(x)) ? x : int(x) + 1 }')
    if [ "$used" -ge "$budget" ]; then
      echo "budget_exceeded=yes used_tokens=$used budget=$budget"
    else
      echo "budget_exceeded=no used_tokens=$used budget=$budget"
    fi
  fi
}

# ---------------------------------------------------------------- round
cmd_round() {
  [ $# -eq 3 ] || die "round: want <dir> <NN> start|end"
  local dir=$1 nn act=$3 now state
  nn=$(_round "$2")
  case $nn in 00|F) die "round: '$2' is not a round number" ;; esac
  _init "$dir"
  now=$(date +%s)
  # state: none | open | closed
  state=$(awk -F'\t' -v r="$nn" 'NR > 1 && $1 == r { s = ($3 == "-" || $3 == "") ? "open" : "closed" }
                                  END { print (s == "" ? "none" : s) }' "$dir/rounds.tsv")
  case $act in
    start)
      case $state in
        closed) echo "$PROG: round $nn already completed" >&2; exit 3 ;;
        open)
          warn "round $nn was started but never ended (halted); restarting it"
          awk -F'\t' -v OFS='\t' -v r="$nn" -v t="$now" 'NR > 1 && $1 == r { $2 = t } { print }' \
            "$dir/rounds.tsv" > "$dir/rounds.tsv.tmp" && mv "$dir/rounds.tsv.tmp" "$dir/rounds.tsv" ;;
        none) printf '%s\t%s\t-\n' "$nn" "$now" >> "$dir/rounds.tsv" ;;
      esac
      echo "round $nn started at $now" ;;
    end)
      [ "$state" = open ] || { echo "$PROG: round $nn has no open start (state: $state)" >&2; exit 3; }
      awk -F'\t' -v OFS='\t' -v r="$nn" -v t="$now" 'NR > 1 && $1 == r { $3 = t } { print }' \
        "$dir/rounds.tsv" > "$dir/rounds.tsv.tmp" && mv "$dir/rounds.tsv.tmp" "$dir/rounds.tsv"
      echo "round $nn ended at $now" ;;
    *) die "round: action must be start or end, got '$act'" ;;
  esac
}

# ---------------------------------------------------------------- totals
cmd_totals() {
  [ $# -ge 1 ] || die "totals: want <dir>"
  local dir=$1 oh=0.15 since=0; shift
  while [ $# -gt 0 ]; do
    _val "$1" $#
    case $1 in
      --overhead) oh=$(_ratio "${2:-}" --overhead); shift 2 ;;
      --since)    since=$(_num "${2:-}" --since); shift 2 ;;
      *) die "totals: unknown argument $1" ;;
    esac
  done
  _init "$dir"
  _effective "$dir/usage.tsv" | awk -F'\t' -v oh="$oh" -v since="$since" '
    function ceil(x) { return (x == int(x)) ? x : int(x) + 1 }
    FNR == 1 { file++; next }
    file == 1 {
      if ($3 != "-" && $3 != "" && $2 + 0 >= since) { done++; wall += $3 - $2; secs[$1] = $3 - $2 }
      next
    }
    $1 + 0 >= since {
      calls++; sum += $5; tok[$2] += $5
      if ($7 ~ /^estimated/) est++
      if (!($2 in seen)) { seen[$2] = 1; order[++n] = $2 }
    }
    END {
      printf "since=%s\ncalls=%d\nestimated_calls=%d\n", since, calls, est
      printf "subagent_tokens=%.0f\noverhead=%s\ntotal_tokens=%.0f\n", sum, oh, ceil(sum * (1 + oh))
      printf "rounds_completed=%d\nround_wall_secs=%d\n", done, wall
      for (i = 1; i <= n; i++) {
        r = order[i]
        key = (r == "00") ? "setup" : (r == "F") ? "final" : "r" r
        printf "%s_tokens=%.0f\n", key, tok[r]
        if (r in secs) printf "%s_secs=%d\n", key, secs[r]
      }
    }' "$dir/rounds.tsv" -
}

# ---------------------------------------------------------------- check
cmd_check() {
  [ $# -ge 1 ] || die "check: want <dir>"
  local dir=$1; shift
  local cap=10 rounds=0 budget=0 deadline=0 r1t=300000 r1s=900 fint=100000 fins=600 oh=0.15 since=0
  while [ $# -gt 0 ]; do
    _val "$1" $#
    case $1 in
      --round-cap)  cap=$(_num "${2:-}" --round-cap); shift 2 ;;
      --rounds)     rounds=$(_num "${2:-}" --rounds); shift 2 ;;
      --budget)     budget=$(_num "${2:-}" --budget); shift 2 ;;
      --deadline)   deadline=$(_num "${2:-}" --deadline); shift 2 ;;
      --r1-tokens)  r1t=$(_num "${2:-}" --r1-tokens); shift 2 ;;
      --r1-secs)    r1s=$(_num "${2:-}" --r1-secs); shift 2 ;;
      --fin-tokens) fint=$(_num "${2:-}" --fin-tokens); shift 2 ;;
      --fin-secs)   fins=$(_num "${2:-}" --fin-secs); shift 2 ;;
      --overhead)   oh=$(_ratio "${2:-}" --overhead); shift 2 ;;
      --since)      since=$(_num "${2:-}" --since); shift 2 ;;
      *) die "check: unknown argument $1" ;;
    esac
  done
  _init "$dir"
  _effective "$dir/usage.tsv" | awk -F'\t' -v now="$(date +%s)" -v cap="$cap" -v rounds="$rounds" -v budget="$budget" \
      -v deadline="$deadline" -v r1t="$r1t" -v r1s="$r1s" -v fint="$fint" -v fins="$fins" \
      -v oh="$oh" -v since="$since" '
    function ceil(x) { return (x == int(x)) ? x : int(x) + 1 }
    # verdict code: 2 normal, 1 final, 0 finalize
    function by_count(left) { return (left >= 2) ? 2 : (left == 1) ? 1 : 0 }
    function by_amount(rem, per, fin) { return (rem >= 2 * per + fin) ? 2 : (rem >= per + fin) ? 1 : 0 }
    function take(code, why) { verdict[why] = code; if (code < best) { best = code; reason = why } }
    FNR == 1 { file++; next }
    file == 1 {
      r = $1 + 0; if (r > maxr) maxr = r
      if ($3 == "-" || $3 == "") { if (open == "" || r < open + 0) open = $1; next }
      ndone++; sec[r] = $3 - $2; closed[r] = 1; if (r > last) last = r
      if ($2 + 0 >= since) done_since++
      next
    }
    {
      if ($2 != "00" && $2 != "F") tok[$2 + 0] += $5
      if ($1 + 0 >= since) used += $5
    }
    END {
      f = 1 + oh
      if (ndone > 0) {
        for (r in closed) { st += tok[r]; ss += sec[r] }
        mt = st / ndone; ms = ss / ndone
        et = (tok[last] > mt) ? tok[last] : mt
        es = (sec[last] > ms) ? sec[last] : ms
        basis = "measured"
      } else { et = r1t; es = r1s; basis = "r1-flags" }
      et = ceil(et * f); es = ceil(es); ft = ceil(fint * f)
      usedf = ceil(used * f)
      best = 3; reason = "none"
      take(by_count(cap - done_since), "round-cap")
      if (rounds > 0) take(by_count(rounds - done_since), "rounds")
      if (budget > 0) {
        remt = budget - usedf
        # used >= budget: stop after the current round (finalization may exceed it)
        if (usedf >= budget) { exceeded = 1; verdict["budget"] = 0 }
        else take(by_amount(remt, et, ft), "budget")
      }
      if (deadline > 0) { rems = deadline - now; take(by_amount(rems, es, fins), "deadline") }
      if (best == 2) reason = "none"
      if (exceeded) { best = 0; reason = "budget-exceeded" }
      split("finalize final normal", name, " ")
      printf "next=%s\nreason=%s\nbudget_exceeded=%s\n", name[best + 1], reason, exceeded ? "yes" : "no"
      printf "round=%02d\nincomplete=%s\n", (open != "") ? open + 0 : maxr + 1, (open != "") ? sprintf("%02d", open + 0) : "none"
      printf "rounds_done=%d\nrounds_done_session=%d\n", done_since, ndone
      printf "estimate_basis=%s\nest_round_tokens=%.0f\nest_round_secs=%.0f\n", basis, et, es
      printf "fin_tokens=%.0f\nfin_secs=%.0f\nreserve_tokens=%.0f\nreserve_secs=%.0f\n", ft, fins, et + ft, es + fins
      printf "used_tokens=%.0f\n", usedf
      printf "remaining_tokens=%s\n", (budget > 0) ? sprintf("%.0f", remt) : "none"
      printf "remaining_secs=%s\n", (deadline > 0) ? sprintf("%.0f", rems) : "none"
      printf "rounds_left=%d\n", ((rounds > 0 && rounds < cap) ? rounds : cap) - done_since
      split("round-cap rounds budget deadline", keys, " ")
      for (k = 1; k <= 4; k++) if (keys[k] in verdict) printf "verdict_%s=%s\n", keys[k], name[verdict[keys[k]] + 1]
    }' "$dir/rounds.tsv" -
}

# ---------------------------------------------------------------- anon
cmd_anon() {
  [ $# -ge 2 ] || die "anon: want <dir> <NN> [--seed N]"
  local dir=$1 nn seed rdir files shuffled n i label src slug out
  nn=$(_round "$2"); shift 2
  seed=$(( $(date +%s) + $$ ))
  while [ $# -gt 0 ]; do
    _val "$1" $#
    case $1 in
      --seed) seed=$(_num "${2:-}" --seed); shift 2 ;;
      *) die "anon: unknown argument $1" ;;
    esac
  done
  rdir="$dir/rounds/r$nn"
  [ -d "$rdir" ] || { echo "$PROG: round directory not found: $rdir" >&2; exit 4; }
  files=$(find "$rdir" -maxdepth 1 -type f -name 'role-*.md' | sort)
  n=$(printf '%s\n' "$files" | grep -c . || true)
  [ "$n" -ge 2 ] || { echo "$PROG: anon needs at least 2 role-*.md files in $rdir (found $n)" >&2; exit 4; }
  [ "$n" -le 26 ] || die "anon: too many role files ($n)"

  mkdir -p "$rdir/anon"
  rm -f "$rdir"/anon/proposal-*.md
  printf 'label\tfile\trole\n' > "$rdir/anon-map.tsv"
  shuffled=$(printf '%s\n' "$files" | awk -v seed="$seed" 'BEGIN { srand(seed) } { printf "%.12f\t%s\n", rand(), $0 }' \
             | sort -n | cut -f2)
  i=0
  while IFS= read -r src; do
    label=$(printf '%s' ABCDEFGHIJKLMNOPQRSTUVWXYZ | cut -c$((i + 1)))
    i=$((i + 1))
    slug=$(awk 'NR == 1 && $0 != "---" { exit } NR == 1 { next } $0 == "---" { exit }
                /^role:[ \t]*/ { sub(/^role:[ \t]*/, ""); sub(/[ \t]+$/, ""); print; exit }' "$src")
    [ -n "$slug" ] || { slug=${src##*/role-}; slug=${slug%.md}; }
    out="$rdir/anon/proposal-$label.md"
    # drop the frontmatter (role, model, round) and mask the role name in the body
    awk -v a="$slug" -v b="$(printf '%s' "$slug" | tr '-' ' ')" -v label="$label" '
      function isw(c) { return c ~ /[A-Za-z0-9_]/ }
      function mask(s, pat,    out, lp, n, i, pre, post) {
        if (pat == "") return s
        lp = tolower(pat); n = length(pat); out = ""
        while ((i = index(tolower(s), lp)) > 0) {
          pre = (i > 1) ? substr(s, i - 1, 1) : ((out == "") ? "" : substr(out, length(out), 1))
          post = substr(s, i + n, 1)
          if ((pre != "" && isw(pre)) || (post != "" && isw(post))) {
            out = out substr(s, 1, i + n - 1); s = substr(s, i + n); continue
          }
          out = out substr(s, 1, i - 1) "[role]"; s = substr(s, i + n)
        }
        return out s
      }
      BEGIN { print "# Proposal " label; print "" }
      NR == 1 && $0 == "---" { infm = 1; next }
      infm { if ($0 == "---") infm = 0; next }
      { print mask(mask($0, a), b) }' "$src" > "$out"
    printf '%s\t%s\t%s\n' "$label" "${src##*/}" "$slug" >> "$rdir/anon-map.tsv"
  done <<LIST
$shuffled
LIST

  echo "anon: $n proposals in $rdir/anon (mapping: $rdir/anon-map.tsv — never show it to roles)"
  # per role: the peer proposals it should critique (everything but its own)
  awk -F'\t' 'NR > 1 { lab[NR] = $1; role[NR] = $3; n = NR }
    END { for (i = 2; i <= n; i++) {
            s = ""
            for (j = 2; j <= n; j++) if (j != i) s = s (s == "" ? "" : " ") "anon/proposal-" lab[j] ".md"
            printf "read.%s=%s\n", role[i], s } }' "$rdir/anon-map.tsv"
}

# _retire_stop <log> <label>: rename an unlabelled "## Stop" heading to
# "## Stop (<label>)", so the session's final Stop stays unique and last
_retire_stop() {
  grep -qxF '## Stop' "$1" || return 0
  awk -v s="$2" '$0 == "## Stop" { print "## Stop (" s ")"; next } { print }' "$1" > "$1.tmp" && mv "$1.tmp" "$1"
}

# ---------------------------------------------------------------- log
cmd_log() {
  [ $# -ge 2 ] || die "log: want <dir> <NN>|resume|stop [flags]"
  local dir=$1 what=$2 kind="" delta=- ideas=- reason="" notes="" oh=0.15 inv="" nn log
  shift 2
  while [ $# -gt 0 ]; do
    _val "$1" $#
    case $1 in
      --kind)       kind=${2:-}; shift 2 ;;
      --delta)      delta=${2:-}; shift 2 ;;
      --new-ideas)  ideas=${2:-}; shift 2 ;;
      --reason)     reason=${2:-}; shift 2 ;;
      --invocation) inv=$(_num "${2:-}" --invocation); shift 2 ;;
      --note)       notes="${notes}- ${2:-}
"; shift 2 ;;
      --overhead)   oh=$(_ratio "${2:-}" --overhead); shift 2 ;;
      *) die "log: unknown argument $1" ;;
    esac
  done
  _init "$dir"
  log="$dir/process-log.md"
  if [ ! -f "$log" ]; then
    warn "process-log.md missing; creating a bare skeleton"
    printf '# Process log\n\n## Timeline\n\n| round | kind | start | end | secs | tokens | delta | new_ideas |\n|---|---|---|---|---|---|---|---|\n%s\n' \
      "$MARKER" > "$log"
  fi

  if [ "$what" = resume ]; then
    # a new invocation: retire the previous Stop, scope the original Setup
    # warnings to invocation 1, and add a "### Resume (invocation N)" entry
    # at the end of the Setup section
    [ -n "$inv" ] && [ "$inv" -ge 2 ] || die "log resume: --invocation N (N >= 2) is required"
    _retire_stop "$log" "invocation $((inv - 1))"
    NOTES=$notes awk -v inv="$inv" -v when="$(_fmt_epoch "$(date +%s)")" '
      function block() {
        print "### Resume (invocation " inv ")"; print ""
        print "- resumed_at: " when
        if (ENVIRON["NOTES"] == "") print "- warnings (invocation " inv "): none"
        else { print "- warnings (invocation " inv "):"; n = split(ENVIRON["NOTES"], l, "\n")
               for (i = 1; i <= n; i++) if (l[i] != "") print "  " l[i] }
        print ""; done = 1
      }
      $0 == "## Setup" { insetup = 1; print; next }
      insetup && /^## / { block(); insetup = 0 }
      insetup && /^- warnings:/ && !scoped { sub(/^- warnings:/, "- warnings (invocation 1):"); scoped = 1 }
      { print }
      END { if (!done) { print ""; block() } }' "$log" > "$log.tmp" && mv "$log.tmp" "$log"
    echo "log: resume (invocation $inv) recorded in $log"
    return 0
  fi

  if grep -qxF '## Stop' "$log"; then
    warn "an earlier '## Stop' is still unlabelled (log resume not run?); labelling it"
    _retire_stop "$log" "earlier invocation"
  fi

  if [ "$what" = stop ]; then
    [ -n "$reason" ] || die "log stop: --reason is required"
    {
      printf '\n## Stop\n\n- stop_reason: %s\n' "$reason"
      cmd_totals "$dir" --overhead "$oh" | sed 's/^/- /; s/=/: /'
      if [ -n "$notes" ]; then printf '\n### Facilitator notes\n\n%s' "$notes"; fi
    } >> "$log"
    echo "log: stop section appended to $log"
    return 0
  fi

  nn=$(_round "$what")
  case $nn in 00|F) die "log: '$what' is not a round number" ;; esac
  [ -n "$kind" ] || die "log: --kind is required for a round entry"
  local entry="$dir/rounds/r$nn/log-entry.md" st en secs stats tok calls est
  [ -f "$entry" ] || { echo "$PROG: missing $entry (write it, then rerun log)" >&2; exit 4; }
  st=$(awk -F'\t' -v r="$nn" 'NR > 1 && $1 == r { s = $2 } END { print (s == "" ? "-" : s) }' "$dir/rounds.tsv")
  en=$(awk -F'\t' -v r="$nn" 'NR > 1 && $1 == r { e = $3 } END { print (e == "" ? "-" : e) }' "$dir/rounds.tsv")
  secs=-
  if [ "$st" != - ] && [ "$en" != - ]; then secs=$((en - st)); fi
  stats=$(_effective "$dir/usage.tsv" | awk -F'\t' -v r="$nn" 'NR > 1 && $2 == r { t += $5; c++; if ($7 ~ /^estimated/) e++ }
                                  END { printf "%.0f %d %d", t, c, e }')
  tok=${stats%% *}; calls=${stats#* }; est=${calls#* }; calls=${calls%% *}

  if grep -qxF "$MARKER" "$log"; then
    awk -v row="| $nn | $kind | $(_fmt_epoch "$st") | $(_fmt_epoch "$en") | $secs | $tok | $delta | $ideas |" \
        -v m="$MARKER" '!done && $0 == m { print row; done = 1 } { print }' "$log" > "$log.tmp" && mv "$log.tmp" "$log"
  else
    warn "timeline marker '$MARKER' not found in $log; timeline row skipped"
  fi
  {
    printf '\n## Round %s — %s\n\n' "$nn" "$kind"
    cat "$entry"
    printf '\n### Usage\n\n'
    printf -- '- subagent_tokens: %s (calls: %s, estimated: %s)\n' "$tok" "$calls" "$est"
    printf -- '- with_overhead: %s (+%s main-session estimate)\n' \
      "$(awk -v t="$tok" -v oh="$oh" 'BEGIN { x = t * (1 + oh); printf "%.0f", (x == int(x)) ? x : int(x) + 1 }')" "$oh"
    printf -- '- wall_secs: %s (%s → %s)\n' "$secs" "$(_fmt_epoch "$st")" "$(_fmt_epoch "$en")"
    if [ -n "$notes" ]; then printf '\n### Facilitator notes\n\n%s' "$notes"; fi
  } >> "$log"
  echo "log: round $nn appended to $log"
}

# ---------------------------------------------------------------- main
[ $# -gt 0 ] || { usage; exit 2; }
case $1 in
  -h|--help) usage; exit 0 ;;
  record|round|totals|check|anon|log) SUB=$1; shift ;;
  *) die "unknown command: $1 (try --help)" ;;
esac
[ $# -gt 0 ] || die "$SUB: session directory required"
"cmd_$SUB" "$@"
