"""Cross the original row and cell ceilings and inspect a wide dataset."""

from pathlib import Path
from tempfile import TemporaryDirectory

from datawash.engine import inspect
from datawash.sources import read_path

with TemporaryDirectory() as tmp:
    p = Path(tmp) / "large.csv"
    n = 300_001
    with p.open("w", encoding="utf8", newline="") as f:
        f.write(",".join(f"id_{i}" for i in range(13)) + "\n")
        for i in range(n):
            f.write(str(i) + ",a,b,c,d,e,f,g,h,i,j,k,l\n")
        f.write(str(n - 1) + ",a,b,c,d,e,f,g,h,i,j,k,l\n")
    frame = read_path(p)
    report = inspect(frame)
    assert frame.size == 3_900_026 and report.rows == 300_002 and report.columns == 13
    assert report.counts["Duplicate rows"] == 1 and report.issues.Record.tolist() == [300002]
    print("Tall file", frame.shape, frame.size, "cells, last record duplicate detected")
    del frame, report
    p.write_text(
        ",".join(f"id_{i}" for i in range(2001)) + "\n" + ",".join(map(str, range(2001))) + "\n",
        encoding="utf8",
    )
    frame = read_path(p)
    report = inspect(frame)
    assert report.columns == 2001 and frame.iloc[0, -1] == "2000"
    print("Wide file", frame.shape, "last column verified")
