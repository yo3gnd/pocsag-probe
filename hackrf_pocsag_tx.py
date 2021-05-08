#!/usr/bin/env python3

import argparse, math, re, subprocess
import tempfile, time
from pathlib import Path

import numpy as np


POCSAG_SYNC = 0x7CD215D8
POCSAG_IDLE = 0x7A89C197
BCH_POLY = 0x769
NUM_BATCH_WORDS = 16
PREAMBLE_BITS = 576

NUMERIC_TABLE = "084 2.6]195-3U7["
NUMERIC_ENCODE = {char: index for index, char in enumerate(NUMERIC_TABLE)}
INTER_TX_PAUSE_SECONDS = 0.2


def format_mhz(freq_hz):
    return f"{freq_hz / 1e6:.3f}"


def render_message_template(message, freq_hz):
    return message.replace("_freq_", format_mhz(freq_hz))


def parse_frequency(value):
    text = str(value).strip().replace("_", "")
    if not text:
        raise argparse.ArgumentTypeError("empty freq")

    try:
        numeric = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"bad freq: {value!r}") from exc

    if numeric <= 0:
        raise argparse.ArgumentTypeError("wtf freq")

    if "." in text:
        hz = int(round(numeric * 1000000))
    else:
        whole = int(round(numeric))
        if whole >= 1000000:
            hz = whole
        elif whole >= 1000:
            hz = whole * 1000
        else:
            hz = whole * 1000000

    return hz


def parse_mhz_strict(value):
    text = str(value).strip().replace("_", "")
    if not re.fullmatch(r"\d+\.\d{3}", text):
        raise argparse.ArgumentTypeError( f"freq format xxx.yyy MHz. this is bad: {value!r}")

    mhz, khz = text.split(".")
    return int(mhz) * 1000000 + int(khz) * 1000


def parse_args():
    parser = argparse.ArgumentParser(
        description="Transmit a POCSAG message with a HackRF One.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--capcode",
        type=int,
        required=True,
        help="Destination RIC.",
    )
    parser.add_argument(
        "--message",
        required=True,
        help="Message payload.",
    )
    parser.add_argument(
        "--freq",
        type=parse_frequency,
        default=parse_frequency("439.9875"),
        help="Transmit frequency. Accepts MHz like 439.9875, kHz like 439987, or Hz like 439987500.",
    )
    parser.add_argument(
        "--min-freq",
        type=parse_mhz_strict,
        help="Minimum transmit frequency; only xxx.yyy MHz format.",
    )
    parser.add_argument(
        "--max-freq",
        type=parse_mhz_strict,
        help="Maximum transmit frequency; xxx.yyy MHz foramt.",
    )
    parser.add_argument(
        "--step",
        type=parse_mhz_strict,
        default=parse_mhz_strict("0.025"),
        help="Frequency step: xxx.yyy only",
    )
    parser.add_argument(
        "--function",
        type=int,
        default=0,
        choices=range(4),
        help="POCSAG function bits 0-3.",
    )
    parser.add_argument(
        "--encoding",
        choices=("alpha", "numeric"),
        default="alpha",
        help="Message encoding",
    )
    parser.add_argument(
        "--baud",
        default="1200",
        help="POCSAG symbol rate: 512, 1200, 2400. Use all to send the message at all the baudrates.",
    )
    parser.add_argument(
        "--deviation",
        type=float,
        default=4500.0,
        help="FSK deviation in Hz.",
    )
    parser.add_argument(
        "--invert",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Reverse the [fsk] polarity!",
    )
    parser.add_argument(
        "--sample-rate",
        type=int,
        default=2457600,
        help="HackRF sample rate in Hz.",
    )
    parser.add_argument(
        "--amplitude",
        type=int,
        default=100,
        help="IQ amplitude, 1..127.",
    )
    parser.add_argument(
        "--tx-gain",
        type=int,
        default=30,
        help="HackRF TX VGA gain in dB: 0 - 47.",
    )
    parser.add_argument(
        "--amp",
        action="store_true",
        help="Enable the HackRF RF amplifier.",
    )
    parser.add_argument(
        "--baseband-filter",
        type=int,
        default=1_750_000,
        help="HackRF baseband filter bandwidth in Hz.",
    )
    parser.add_argument(
        "--serial",
        help="Optional HackRF serial number to use.",
    )
    parser.add_argument(
        "--save-iq",
        type=Path,
        help="Optional output path for the generated signed int8 IQ file.",
    )
    parser.add_argument(
        "--no-transmit",
        action="store_true",
        help="Generate the waveform but do not key the transmitter.",
    )
    args = parser.parse_args()

    if (args.min_freq is None) != (args.max_freq is None):
        parser.error("--min-freq and --max-freq must be provided together")

    if args.step <= 0:
        parser.error("--step must be positive")

    if args.min_freq is not None and args.max_freq < args.min_freq:
        parser.error("--max-freq must be greater than or equal to --min-freq")

    return args


def parse_baud(value):
    text = str(value).strip().lower()
    if text == "all":
        return "all"

    try:
        baud = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"bad baud") from exc

    if baud not in (512, 1200, 2400):
        raise argparse.ArgumentTypeError("bad baud")
    return baud


def resolve_bauds(value):
    parsed = parse_baud(value)
    if parsed == "all":
        return [512, 1200, 2400]
    return [parsed]


def resolve_frequencies(args):
    if args.min_freq is None:
        return [args.freq]

    freqs = []
    current = args.min_freq
    while current <= args.max_freq:
        freqs.append(current)
        current += args.step
    return freqs


def even_parity(value):
    return bin(value).count("1") & 1


def pocsag_code(data):
    ret = data << 10
    shreg = ret
    mask = 1 << 30
    coeff = BCH_POLY << 20
    for _ in range(21):
        if shreg & mask:
            shreg ^= coeff
        mask >>= 1
        coeff >>= 1
    ret ^= shreg
    return (ret << 1) | even_parity(ret)


def reverse7(value):
    result = 0
    for _ in range(7):
        result = (result << 1) | (value & 1)
        value >>= 1
    return result


def encode_alpha_bits(message):
    bits = []
    for char in message:
        code = ord(char)
        if code > 0x7F:
            raise ValueError(f"character {char!r} is outside 7-bit ASCII")
        encoded = reverse7(code & 0x7F)
        bits.extend((encoded >> shift) & 1 for shift in range(6, -1, -1))
    return bits


def encode_numeric_bits(message):
    bits = []
    for char in message:
        if char not in NUMERIC_ENCODE:
            raise ValueError(
                f"character {char!r} is not supported in numeric mode; "
                f"allowed: {NUMERIC_TABLE!r}"
            )
        nibble = NUMERIC_ENCODE[char]
        bits.extend((nibble >> shift) & 1 for shift in range(3, -1, -1))
    return bits


def bits_to_message_words(bits):
    padded = list(bits)
    while len(padded) % 20:
        padded.append(0)

    words = []
    for start in range(0, len(padded), 20):
        payload = 0
        for bit in padded[start : start + 20]:
            payload = (payload << 1) | bit
        words.append(pocsag_code((1 << 20) | payload))
    return words


def make_address_word(capcode, function):
    payload = ((capcode >> 3) << 2) | (function & 0x3)
    return pocsag_code(payload)


def build_codewords(capcode, function, message_words):
    frame = capcode & 0x7
    slot = frame * 2
    batch = [POCSAG_IDLE] * NUM_BATCH_WORDS
    batch[slot] = make_address_word(capcode, function)
    slot += 1

    batches = []
    for word in message_words:
        if slot >= NUM_BATCH_WORDS:
            batches.append(batch)
            batch = [POCSAG_IDLE] * NUM_BATCH_WORDS
            slot = 0
        batch[slot] = word
        slot += 1
    batches.append(batch)

    codewords = []
    for current in batches:
        codewords.append(POCSAG_SYNC)
        codewords.extend(current)
    return codewords


def codewords_to_bits(codewords):
    bits = [1 if index % 2 == 0 else 0 for index in range(PREAMBLE_BITS)]
    for word in codewords:
        bits.extend((word >> shift) & 1 for shift in range(31, -1, -1))
    return bits


def generate_iq(args, bits):
    samples_per_bit = args.sample_rate / args.baud
    if not samples_per_bit.is_integer():
        raise ValueError( f"sample rate {args.sample_rate} must be a multiple of baud: {args.baud}. yeah, sorry, i am lazy like that")

    samples_per_bit = int(samples_per_bit)
    one_level, zero_level = (-1.0, 1.0) if args.invert else (1.0, -1.0)
    bit_values = np.where(np.array(bits, dtype=np.int8) == 1, one_level, zero_level)
    freq = np.repeat(bit_values * args.deviation, samples_per_bit)
    phase = np.cumsum((2.0 * math.pi / args.sample_rate) * freq, dtype=np.float64)
    samples = np.exp(1j * phase)

    amplitude = max(1, min(127, int(args.amplitude)))
    i = np.round(np.real(samples) * amplitude).astype(np.int8)
    q = np.round(np.imag(samples) * amplitude).astype(np.int8)
    iq = np.empty(i.size * 2, dtype=np.int8)
    iq[0::2] = i
    iq[1::2] = q
    return iq


def build_waveform(args):
    rendered_message = render_message_template(args.message, args.freq)

    if args.encoding == "alpha":
        message_bits = encode_alpha_bits(rendered_message)
    else:
        message_bits = encode_numeric_bits(rendered_message)

    message_words = bits_to_message_words(message_bits)
    codewords = build_codewords(args.capcode, args.function, message_words)
    bits = codewords_to_bits(codewords)
    iq = generate_iq(args, bits)
    duration = len(iq) / 2 / args.sample_rate
    return iq, duration, len(codewords), rendered_message


def run_hackrf_transfer(args, iq_path):
    cmd = [
        "hackrf_transfer",
        "-t",
        str(iq_path),
        "-f",
        str(int(args.freq)),
        "-s",
        str(int(args.sample_rate)),
        "-x",
        str(int(args.tx_gain)),
        "-a",
        "1" if args.amp else "0",
        "-b",
        str(int(args.baseband_filter)),
    ]
    if args.serial:
        cmd[1:1] = ["-d", args.serial]
    subprocess.run(cmd, check=True)


def get_iq_path(args, baud, freq_hz, multi_variant):
    if not args.save_iq:
        temp = tempfile.NamedTemporaryFile(
            prefix=f"hackrf-pocsag-{format_mhz(freq_hz).replace('.', '_')}MHz-{baud}-",
            suffix=".cs8",
            delete=False,
        )
        temp.close()
        return Path(temp.name), True

    if not multi_variant:
        return args.save_iq, False

    suffix = args.save_iq.suffix or ".cs8"
    stem = args.save_iq.stem if args.save_iq.suffix else args.save_iq.name
    parent = args.save_iq.parent
    freq_label = f"{format_mhz(freq_hz).replace('.', '_')}MHz"
    return parent / f"{stem}_{freq_label}_{baud}{suffix}", False


def run_once(args, baud, freq_hz, multi_variant):
    args.baud = baud
    args.freq = freq_hz
    iq, duration, codeword_count, rendered_message = build_waveform(args)

    print(f"Prepared POCSAG {args.baud} message for capcode {args.capcode} " f"on {format_mhz(args.freq)} MHz")
    print(f"encoding={args.encoding} function={args.function} " f"codewords={codeword_count} duration={duration:.3f}s")
    print(f"message={rendered_message!r}")

    iq_path, should_cleanup = get_iq_path(args, baud, freq_hz, multi_variant)
    iq_path.write_bytes(iq.tobytes())

    print(f"IQ file: {iq_path}")

    if args.no_transmit:
        return

    try:
        run_hackrf_transfer(args, iq_path)
    finally:
        if should_cleanup:
            iq_path.unlink(missing_ok=True)


def main():
    args = parse_args()
    bauds = resolve_bauds(args.baud)
    freqs = resolve_frequencies(args)
    multi_variant = len(bauds) > 1 or len(freqs) > 1

    total_runs = len(freqs) * len(bauds)
    run_index = 0

    for freq_hz in freqs:
        for baud in bauds:
            run_once(args, baud, freq_hz, multi_variant)
            run_index += 1
            if run_index < total_runs:
                print(f"Waiting {INTER_TX_PAUSE_SECONDS:.1f} s before next transmission")
                time.sleep(INTER_TX_PAUSE_SECONDS)


if __name__ == "__main__":
    main()
