# File Transfer

A small desktop window for sending a file or folder straight to one other person, on Windows, Mac
or Linux. The connection and all the encryption come from
[magic-wormhole](https://github.com/magic-wormhole/magic-wormhole).

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which also installs Python
if it is missing. Then:

```
git clone https://github.com/margaux-faurie/file-transfer
cd file-transfer
uv run file-transfer
```

The last line installs everything the first time, including magic-wormhole, and opens the window.
Use it again to start the app later.

To build an app that people can open without installing anything, run this on the system it is for:

```
uv run --group package build_app.py
```

The result is in `dist`. It is not signed, so Windows and macOS warn before opening it.

## Use

1. **Sender:** drop a file or folder on the Send tab, then give the code to the other person.
2. **Receiver:** paste the code on the Receive tab. A check code appears. Send it back on a call or
   in a chat where the sender knows it is you.
3. **Sender:** paste the check code. The file name and the file are sent only if it matches.
4. **Receiver:** look at the name and size, choose a folder and accept.

Both windows must stay open until the end. The other person can also use the standard command:
`wormhole receive --verify`, whose "Verifier" is the check code, or `wormhole send`.

## Is it going to the right person?

| Risk | Protected? |
| --- | --- |
| The servers or someone on the network read the file | Yes. It is encrypted between the two computers. |
| A stranger guesses the code | Yes. A guess has 1 chance in 4 billion, and a wrong one ends the transfer. |
| Someone gets hold of the code and uses it first | Yes, if the check code comes from the right person. |
| Someone who has the code sits in between | Yes, the check codes then differ. |
| You accept a check code from an impostor | **No.** Get it on a call, or in a chat other than the one you used for the code. |
| One of the two computers is infected | **No.** |

The check code is long on purpose: a short one can be forged in seconds. Copy and paste it.

The receiver should only accept files they expect. The app cleans up file names and marks received
files as downloaded, so Windows and macOS can warn before opening them. It does not scan for viruses.

## Which servers it contacts

| Address | Purpose | What it can see |
| --- | --- | --- |
| `relay.magic-wormhole.io` (port 443) | Introduces the two computers | IP addresses, times, the number in the code |
| `transit.magic-wormhole.io` (port 4001) | Passes on the encrypted file when the computers cannot connect directly | IP addresses, times, amount of data |
| The other person's computer | Direct connection, used when possible | Your IP address |

There are no analytics and no update checks. Volunteers run the two servers, without a guarantee that
they are always available. To use your own, set `WORMHOLE_RELAY_URL` and `WORMHOLE_TRANSIT_HELPER` as
the `wormhole` command does; both people need the same mailbox server.

## Limits

- One file or folder at a time in each direction. An interrupted transfer starts again from zero.
- A wrong number in the code looks the same as an absent person: the app keeps waiting and says so
  after 30 seconds.
- Receiving a folder temporarily needs about twice its size in free space.
- Links to other folders inside a folder are not followed.
- An existing file is never replaced without asking, and an existing folder is never replaced.
- Copied codes are removed from the clipboard afterwards, but clipboard history tools may keep them.
- The first transfer may trigger a firewall question. If you refuse, files go through the relay.

## Development

```
uv run pytest
uv run ruff check .
```

The tests run real transfers between separate processes and compare checksums. They use private
servers on your computer, so they need no internet.

| File in `src/file_transfer` | Role |
| --- | --- |
| `window.py` | What you see |
| `worker_process.py` | Starts one worker process per transfer and talks to it |
| `worker.py` | The worker: runs one transfer and reports back |
| `sending.py`, `receiving.py` | The steps of each transfer |
| `link.py` | The only file that uses magic-wormhole |
| `files.py` | Safe names, saving without overwriting, unpacking folders |
| `problems.py` | Every error message |

## License

[MIT](LICENSE)
