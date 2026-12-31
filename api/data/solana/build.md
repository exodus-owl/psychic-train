# The program that counts a block of Solana

`payers.zig` is the source, `payers.wasm` is what runs at the provider, `payers.sha256` says which file that is. CI does not build it and never asks a provider (`api/tests/data/test_solana_activity.py` runs the file in Node on blocks that it makes up).

After a change of `payers.zig`, in this folder, with Zig 0.17.1 (`pip install ziglang==0.17.1`):

```
python -m ziglang build-exe payers.zig -target wasm32-freestanding -O ReleaseSmall -fno-entry --export=map_payers --export=alloc --export=dealloc -fstrip -femit-bin=payers.wasm
python -c "import hashlib, pathlib; pathlib.Path('payers.sha256').write_text(hashlib.sha256(pathlib.Path('payers.wasm').read_bytes()).hexdigest() + '\n')"
```

Another number after the same command means another version of Zig, or a changed source.
