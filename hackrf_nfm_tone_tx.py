#!/usr/bin/env python3

import argparse, math, osmosdr
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from fractions import Fraction
from gnuradio import analog, blocks, filter, gr


def parse_frequency(value):
    text = str(value).strip().replace("_", "")
    if not text: raise argparse.ArgumentTypeError()

    if "." in text:
        if "." not in text or text.count(".") != 1:
            raise argparse.ArgumentTypeError()
        left, right = text.split(".")
        if not left or not right or not left.isdigit() or not right.isdigit():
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


def parse_args():
    parser = argparse.ArgumentParser(
        description="tx nfm tones with a hackrf ",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--freq",
        type=parse_frequency,
        default=parse_frequency("433.920"),
        help="tx freq, use MHz or Hz",
    )
    parser.add_argument(
        "--tone",
        type=float,
        default=440.0,
        help="audio freq",
    )


    parser.add_argument(
        "--deviation",
        type=float,
        default=2500.0,
        help="fm dev",
    )

    parser.add_argument( "--audio-rate", type=float, default=50000.0, help="fm generation pre resample")
    parser.add_argument( "--sample-rate", type=float, default=8000000.0, help="complex sample rate")
    parser.add_argument( "--duration", type=float, default=5, help="duration")
    parser.add_argument( "--tone-level", type=float, default=1.0, help="1.0 = max @ set deviation")

    parser.add_argument(
        "--gain-if",
        type=float,
        default=20.0,
        help="if tx gain: 0-47"
    )
    parser.add_argument( "--rf-gain", type=float, default=0.0, choices=(0.0, 14.0), help="rf gain 0-14")

    parser.add_argument( "--bw", type=float, default=1750000.0, help="baseband filter width")



    return parser.parse_args()


def get_resample_ratio(sample_rate, audio_rate):
    ratio = Fraction(sample_rate / audio_rate).limit_denominator(10_000)
    realized_rate = audio_rate * ratio.numerator / ratio.denominator
    rel_error = abs(realized_rate - sample_rate) / sample_rate
    if rel_error > 1e-9: raise ValueError(f"sample-rate/audio-rate fucked: {sample_rate} / {audio_rate}")
    return ratio.numerator, ratio.denominator


def build_flowgraph(args):
    tb = gr.top_block()

    tone = analog.sig_source_f(args.audio_rate, analog.GR_SIN_WAVE, args.tone, args.tone_level, 0.0)

    fm = analog.frequency_modulator_fc(2.0 * math.pi * args.deviation / args.audio_rate)

    interp, decim = get_resample_ratio(args.sample_rate, args.audio_rate)
    upsampler = filter.rational_resampler_ccc(
        interpolation=interp,
        decimation=decim,
    )

    sample_count = int(args.sample_rate * args.duration)
    if sample_count <= 0:
        raise ValueError()

    head = blocks.head(gr.sizeof_gr_complex, sample_count)

    sink = osmosdr.sink(args="numchan=1 hackrf=0")
    sink.set_sample_rate(args.sample_rate)
    sink.set_center_freq(args.freq, 0)
    sink.set_bandwidth(args.bandwidth, 0)

    sink.set_gain(args.rf_gain, "RF", 0)
    sink.set_gain(args.gain_if, "IF", 0)

    tb.connect(tone, fm, upsampler, head, sink)



    return tb


def main():
    args = parse_args()
    tb = build_flowgraph(args)

    rt_status = gr.enable_realtime_scheduling()

    print( f"Transmitting {args.tone:.1f} Hz FM tone on {args.freq / 1e6:.6f} MHz for {args.duration:.1f} s")
    print( f"audio_rate={args.audio_rate:.0f} sr={args.sample_rate:.0f} dev={args.deviation:.0f} if_gain={args.if_gain:.0f} rf_gain={args.rf_gain:.0f}"
    )
    if rt_status != gr.RT_OK:
        print(f"warning: realtime not enabled ({rt_status})")
    tb.run()
    print("Transmit complete")


if __name__ == "__main__":
    main()
