# pocsag probe

This is a tool for the slightly annoying case where a POCSAG pager turns up with no useful tuning information, dubious paperwork, and perhaps not even a known RIC. One could build yet another programming interface for it. One could also choose not to, which is where this little contraption comes in.

It throws POCSAG through a HackRF or `rpitx`, sweeps frequencies, walks RIC ranges, reads RICs from a file, and expands partial RIC patterns when the label on the back has become more of a suggestion than a specification. The point is not elegance. The point is to automate the boring detective work until the pager finally admits what it is listening for.

Message templates can include `_freq_`, `_ric_`, `_dt_`, `_date_`, `_tm_`, `_tm_utc_`, `_time_`, `_time_utc_`, and `_timeext_`, and the default progress view keeps the scrolling nonsense to a minimum while it gets on with the job.

You can sweep frequencies and search partial RIC patterns. If the sticker only says something like `3xx21x`, the tool expands that into the valid 7-digit candidates and tries the lot: `0300210`, `0300211`, `0300212`, and so on, up through `1399219`, clipped to the actual POCSAG limit rather than marching off into invalid address space.

<p align="center">
  <img src="docs/1.webp" height="240" />
  <img src="docs/2.webp" height="240" />
</p>
<p align="center"><em>Here is such a case with an old Motorola: no known frequency, and only a partial RIC, <code>0118</code>. This one was fired into a dummy load with a HackRF.</em></p>

## usage

Send one message to one RIC:

```bash
python3 pocsag_probe.py --ric 320118 --freq 153.850 --message 'test'
```

Use `rpitx` instead of HackRF:

```bash
python3 pocsag_probe.py --target rpitx --rpitx-dir /root/rpitx-ui/build/src --ric 320118 --freq 153.850 --message 'test'
```

Sweep a frequency range:

```bash
python3 pocsag_probe.py --ric 320118 --min-freq 153.800 --max-freq 153.900 --step 0.0125 --message 'test _freq_'
```

Walk a RIC range:

```bash
python3 pocsag_probe.py --ric-min 320100 --ric-max 320130 --freq 153.850 --message 'test _ric_'
```

Read RICs from a file, one per line:

```bash
python3 pocsag_probe.py --ric-file rics.txt --freq 153.850 --message 'test _ric_'
```

Search partial RICs:

```bash
python3 pocsag_probe.py --ric-search '7152' --freq 153.850 --message 'test _ric_'
python3 pocsag_probe.py --ric-search 'xxx7152' --freq 153.850 --message 'test _ric_'
python3 pocsag_probe.py --ric-search '3201x8' --freq 153.850 --message 'test _ric_'
```

Pattern notes:

- `7152` means suffix search, effectively `*7152`
- `x` and `?` mean one unknown digit
- `*` expands to however many digits are needed to make a 7-digit RIC
- valid RICs stop at `2097151`, so the search clips there rather than wandering off into nonsense
