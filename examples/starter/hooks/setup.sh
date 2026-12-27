# Local demonstration only. Confirm delivery without printing or copying the flag.
test -s "$INSTANCER_FLAG_FILE"
touch .app-ready
# Synthetic values for the team-only credentials API.
printf '{"expires_at_ms":%s,"values":{"username":"demo","access_code":"sample-%s"}}\n' \
    "$(( ($(date +%s) + 300) * 1000 ))" "$INSTANCER_GENERATION"
