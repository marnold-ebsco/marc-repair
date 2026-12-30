import sys
from pymarc import MARCReader
for r in MARCReader(open(sys.argv[1], "rb")):
    print(r["001"].data, [(f.tag, [(s.code, s.value) for s in f.subfields]) for f in r.get_fields("650", "651", "100", "700", "891", "020", "035")])
