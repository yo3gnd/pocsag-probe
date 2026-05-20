#!/usr/bin/env python3

import argparse, math, re, shutil, subprocess, tempfile, time
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import numpy as np


POCSAG_SYNC = 0x7CD215D8
POCSAG_IDLE = 0x7A89C197
BCH_POLY = 0x769
NUM_BATCH_WORDS = 16
PREAMBLE_BITS = 576
MAX_RIC = (1 << 21) - 1

NUMERIC_TABLE = "084 2.6]195-3U7["
NUMERIC_ENCODE = {char: index for index, char in enumerate(NUMERIC_TABLE)}
INTER_TX_PAUSE_SECONDS = 0.2


def format_mhz(freq_hz):
    return f"{freq_hz / 1e6:.3f}"


def fmt_ric(ric):
    return str(ric).zfill(len(str(MAX_RIC)))


def fmt_pf(freq_hz):
    s = f"{freq_hz / 1e6:.6f}"
    l, r = s.split(".")
    r = r.rstrip("0")
    if len(r) < 3: r = r.ljust(3, "0")
    return l + "." + r


def render_message_template(message, freq_hz, ric):
    now = datetime.now()
    utc = datetime.utcnow()
    return message.replace("_freq_", format_mhz(freq_hz)).replace("_ric_", fmt_ric(ric)).replace("_dt_", now.strftime("%Y-%m-%d")).replace("_date_", now.strftime("%a, %d %b %Y")).replace("_tm_utc_", utc.strftime("%H%M%S")).replace("_tm_", now.strftime("%H%M%S")).replace("_time_utc_", utc.strftime("%H:%M")).replace("_time_", now.strftime("%H:%M")).replace("_timeext_", now.strftime("%H:%M:%S"))


def parse_frequency(value):
    text = str(value).strip().replace("_", "")
    if not text: raise argparse.ArgumentTypeError()

    if "." in text:
        if not re.fullmatch(r"\d+\.\d+", text):
            raise argparse.ArgumentTypeError()
        try:
            hz = int((Decimal(text) * 1000000).to_integral_value(rounding=ROUND_HALF_UP))
        except InvalidOperation:
            raise argparse.ArgumentTypeError()
    else:
        if not text.isdigit():
            raise argparse.ArgumentTypeError()
        hz = int(text)

    if hz <= 0:
        raise argparse.ArgumentTypeError()
    return hz


def parse_mhz_strict(value):
    return parse_frequency(value)


def parse_ric(v):
    try: ric = int(str(v).strip(), 10)
    except ValueError: raise argparse.ArgumentTypeError()
    if ric < 0 or ric > MAX_RIC: raise argparse.ArgumentTypeError()
    return ric


def expand_ric_search(pat):
    s = str(pat).strip()
    if not s: raise ValueError()
    s = s.replace("x", "?").replace("X", "?")

    if s.isdigit():
        if len(s) < len(str(MAX_RIC)): s = "*" + s
        else:
            try: v = parse_ric(s)
            except argparse.ArgumentTypeError: raise ValueError()
            return [v]

    if "*" not in s and len(s) < len(str(MAX_RIC)): s = "*" + s

    if any(ch not in "0123456789?*" for ch in s): raise ValueError()
    if s.count("*") > 1: raise ValueError()

    if "*" in s:
        i = s.index("*")
        if "?" in s[:i]: raise ValueError()
        n = 8 - len(s)
        if n <= 0: raise ValueError()
        s = s.replace("*", "?" * n)

    if len(s) != len(str(MAX_RIC)): raise ValueError()

    out = []

    def go(i, cur):
        if i == len(s):
            v = int(cur)
            if v <= MAX_RIC: out.append(v)
            return
        ch = s[i]
        if ch == "?":
            for d in "0123456789": go(i + 1, cur + d)
            return
        go(i + 1, cur + ch)

    go(0, "")
    if not out: raise ValueError()
    return out


def parse_args():
    parser = argparse.ArgumentParser(
        description="Transmit a POCSAG message with a HackRF One.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--ric", type=parse_ric, help="Destination RIC.")
    parser.add_argument("--ric-search", help="ric search")
    parser.add_argument("--ric-min", type=parse_ric, help="ric start")
    parser.add_argument("--ric-max", type=parse_ric, help="ric end")
    parser.add_argument("--ric-file", type=Path, help="ric list")
    parser.add_argument(
        "--message",
        required=True,
        help="Message payload.",
    )
    parser.add_argument(
        "--freq",
        type=parse_frequency,
        default=parse_frequency("439.9875"),
        help="Transmit frequency. Use MHz like 439.9875 or Hz like 439987500.",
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
    parser.add_argument("--target", choices=("hackrf", "rpitx"), default="hackrf", help="tx")
    parser.add_argument("--rpitx-dir", type=Path, help="rpitx dir")
    parser.add_argument(
        "--no-transmit",
        action="store_true",
        help="Generate the waveform but do not key the transmitter.",
    )
    parser.add_argument("--no-progress", action="store_true", help="progress")
    args = parser.parse_args()

    if (args.min_freq is None) != (args.max_freq is None):
        parser.error("--min-freq and --max-freq must be provided together")

    if not args.ric_file and (args.ric_min is None) != (args.ric_max is None): parser.error("--ric-min and --ric-max must be provided together")

    if args.step <= 0:
        parser.error("--step must be positive")

    if args.min_freq is not None and args.max_freq < args.min_freq:
        parser.error("--max-freq must be greater than or equal to --min-freq")

    if not args.ric_file and args.ric_min is not None and args.ric_max < args.ric_min: parser.error("--ric-max must be greater than or equal to --ric-min")

    if args.ric_search and (args.ric is not None or args.ric_min is not None or args.ric_max is not None or args.ric_file is not None): parser.error("pick one ric source")

    if args.ric_search is None and args.ric_file is None and args.ric is None and args.ric_min is None: parser.error("--ric needed")
    if args.target == "rpitx" and args.rpitx_dir is None: parser.error("--rpitx-dir needed")
    if args.target == "rpitx" and args.save_iq: parser.error("no save-iq on rpitx")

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


def resolve_rics(args):
    if args.ric_search: return expand_ric_search(args.ric_search)

    if args.ric_file:
        rs = []
        for ln in args.ric_file.read_text().splitlines():
            ln = ln.strip()
            if not ln: continue
            try: rs.append(parse_ric(ln))
            except argparse.ArgumentTypeError:
                if args.no_progress: print(f"bad ric {ln!r}")
        if not rs: raise ValueError()
        return rs

    if args.ric_min is not None: return list(range(args.ric_min, args.ric_max + 1))

    return [args.ric]


def even_parity(value):
    return value.bit_count() & 1


def pbar(sent, total, freq_hz, ric, cw, fw):
    p = 0 if total <= 0 else int((sent * 100) / total)
    cnt = f"{sent:>{cw}}/{str(total).ljust(cw)}"
    freq = fmt_pf(freq_hz).ljust(fw)
    tail = f"] {p:3d}% {cnt}  {freq} {fmt_ric(ric)}"
    cols = shutil.get_terminal_size((80, 20)).columns
    w = cols - len(tail) - 1
    if w < 1: w = 1
    n = 0 if total <= 0 else (sent * w) // total
    return "[" + ("#" * n) + ("-" * (w - n)) + tail


def prog(sent, total, freq_hz, ric, cw, fw):
    print("\r" + pbar(sent, total, freq_hz, ric, cw, fw), end="", flush=True)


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


def make_address_word(ric, function):
    payload = ((ric >> 3) << 2) | (function & 0x3)
    return pocsag_code(payload)


def build_codewords(ric, function, message_words):
    frame = ric & 0x7
    slot = frame * 2
    batch = [POCSAG_IDLE] * NUM_BATCH_WORDS
    batch[slot] = make_address_word(ric, function)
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
    rendered_message = render_message_template(args.message, args.freq, args.ric)

    if args.encoding == "alpha":
        message_bits = encode_alpha_bits(rendered_message)
    else:
        message_bits = encode_numeric_bits(rendered_message)

    message_words = bits_to_message_words(message_bits)
    codewords = build_codewords(args.ric, args.function, message_words)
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
    if args.no_progress: subprocess.run(cmd, check=True)
    else: subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def rpbin(args):
    p = args.rpitx_dir / "pocsag"
    if not p.is_file(): raise ValueError()
    return p


def run_rpitx(args, msg):
    cmd = ["sudo", str(rpbin(args)), "-f", str(int(args.freq)), "-r", str(int(args.baud)), "-b", str(int(args.function)), "-t", "1"]
    if args.encoding == "numeric": cmd.append("-n")
    if not args.invert: cmd.append("-i")
    data = f"{args.ric}:{msg}".encode()
    if args.no_progress: subprocess.run(cmd, input=data, check=True)
    else: subprocess.run(cmd, input=data, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def get_iq_path(args, baud, freq_hz, ric, multi_variant):
    if not args.save_iq:
        temp = tempfile.NamedTemporaryFile(
            prefix=f"hackrf-pocsag-{format_mhz(freq_hz).replace('.', '_')}MHz-ric{ric}-{baud}-",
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
    return parent / f"{stem}_{freq_label}_ric{ric}_{baud}{suffix}", False


def run_once(args, ric, baud, freq_hz, multi_variant):
    args.ric = ric
    args.baud = baud
    args.freq = freq_hz
    if args.target == "rpitx":
        msg = render_message_template(args.message, args.freq, args.ric)
        if args.no_progress:
            print(f"Prepared RPiTX POCSAG {args.baud} message for ric {args.ric} " f"on {format_mhz(args.freq)} MHz")
            print(f"encoding={args.encoding} function={args.function}")
            print(f"message={msg!r}")
        if args.no_transmit: return
        run_rpitx(args, msg)
        return

    iq, duration, codeword_count, rendered_message = build_waveform(args)

    if args.no_progress:
        print(f"Prepared POCSAG {args.baud} message for ric {args.ric} " f"on {format_mhz(args.freq)} MHz")
        print(f"encoding={args.encoding} function={args.function} " f"codewords={codeword_count} duration={duration:.3f}s")
        print(f"message={rendered_message!r}")

    iq_path, should_cleanup = get_iq_path(args, baud, freq_hz, ric, multi_variant)
    iq_path.write_bytes(iq.tobytes())

    if args.no_progress: print(f"IQ file: {iq_path}")

    if args.no_transmit: return

    try: run_hackrf_transfer(args, iq_path)
    finally:
        if should_cleanup: iq_path.unlink(missing_ok=True)


def main():
    args = parse_args()
    bauds = resolve_bauds(args.baud)
    freqs = resolve_frequencies(args)
    rics = resolve_rics(args)
    multi_variant = len(bauds) > 1 or len(freqs) > 1 or len(rics) > 1

    total_runs = len(freqs) * len(bauds) * len(rics)
    run_index = 0
    cw = len(str(total_runs))
    fw = max(len(fmt_pf(freq_hz)) for freq_hz in freqs)

    for freq_hz in freqs:
        for ric in rics:
            for baud in bauds:
                if not args.no_progress: prog(run_index, total_runs, freq_hz, ric, cw, fw)
                run_once(args, ric, baud, freq_hz, multi_variant)
                run_index += 1
                if not args.no_progress: prog(run_index, total_runs, freq_hz, ric, cw, fw)
                if run_index < total_runs and args.no_progress:
                    print(f"Waiting {INTER_TX_PAUSE_SECONDS:.1f} s before next transmission")
                    time.sleep(INTER_TX_PAUSE_SECONDS)
                elif run_index < total_runs:
                    time.sleep(INTER_TX_PAUSE_SECONDS)

    if not args.no_progress: print()


if __name__ == "__main__":
    main()
