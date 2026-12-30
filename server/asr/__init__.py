"""Independent FlashCUA ears service with a streaming Paraformer backend."""

# Optional reset header on the private ASR socket. Outside the PCM size range.
# Legacy peers continue to send a zero header and get only words/sentences.
ONSET_HEADER = 0x80000000

# Only the local replay tool uses this optional marker. It requests a reply
# once prior recognizer jobs have been delivered. EOF still cancels a live user.
PROBE_DRAIN = 0x80000001
