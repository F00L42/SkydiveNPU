"""Independent FlashCUA ears service with a streaming Paraformer backend."""

# Optional reset header on the private ASR socket. Outside the PCM size range.
# Legacy peers continue to send a zero header and get only words/sentences.
ONSET_HEADER = 0x80000000
