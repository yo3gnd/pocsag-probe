# pocsag enumerator

This is for the slightly annoying case where a pager turns up with no useful tuning information, dubious paperwork, and perhaps not even a known RIC. One could build yet another programming interface for it. One could also choose not to, which is where this little contraption comes in.

It throws POCSAG through a HackRF or `rpitx`, sweeps frequencies, walks RIC ranges, reads RICs from a file, and expands partial RIC patterns when the label on the back has become more of a suggestion than a specification.

The point is not elegance. The point is to automate the boring detective work until the pager finally admits what it is listening for.

Message templates can include `_freq_` and `_ric_`, and the default progress view keeps the scrolling nonsense to a minimum while it gets on with the job.

## usage

Send one message to one RIC:

```bash
python3 hackrf_pocsag_tx.py --ric 320118 --freq 153.850 --message 'test'
```

Use `rpitx` instead of HackRF:

```bash
python3 hackrf_pocsag_tx.py --target rpitx --rpitx-dir /root/rpitx-ui/build/src --ric 320118 --freq 153.850 --message 'test'
```

Sweep a frequency range:

```bash
python3 hackrf_pocsag_tx.py --ric 320118 --min-freq 153.800 --max-freq 153.900 --step 0.0125 --message 'test _freq_'
```

Walk a RIC range:

```bash
python3 hackrf_pocsag_tx.py --ric-min 320100 --ric-max 320130 --freq 153.850 --message 'test _ric_'
```

Read RICs from a file, one per line:

```bash
python3 hackrf_pocsag_tx.py --ric-file rics.txt --freq 153.850 --message 'test _ric_'
```

Search partial RICs:

```bash
python3 hackrf_pocsag_tx.py --ric-search '7152' --freq 153.850 --message 'test _ric_'
python3 hackrf_pocsag_tx.py --ric-search 'xxx7152' --freq 153.850 --message 'test _ric_'
python3 hackrf_pocsag_tx.py --ric-search '3201x8' --freq 153.850 --message 'test _ric_'
```

Pattern notes:

- `7152` means suffix search, effectively `*7152`
- `x` and `?` mean one unknown digit
- `*` expands to however many digits are needed to make a 7-digit RIC
- valid RICs stop at `2097151`, so the search clips there rather than wandering off into nonsense
