"""Build the local M2-derived diagnostic; no device interaction is performed."""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate'
OUT = ROOT / 'SmartDose_Pi_ByteCountProbe'
text = (BASE / 'SmartDose_Pi_BoundedMemoryCandidate.ino').read_text(encoding='utf8')

def replace(before, after):
    global text
    if text.count(before) != 1:
        raise ValueError('Candidate anchor missing or ambiguous')
    text = text.replace(before, after, 1)

replace('  uint8_t configProbePoolKiB;\n', '''  uint8_t configProbePoolKiB;
  bool batchBytesValid;
  uint32_t batchBytes;
  int32_t batchLength;
  uint32_t batchParseMs;
  uint32_t batchEndHeap;
  uint32_t batchEndLargest;
''')
replace('        const uint32_t cycle = pageTick / 6;\n        const uint8_t page = pageTick % 6;',
        '        const uint32_t cycle = pageTick / 9;\n        const uint8_t page = pageTick % 9;')
replace('''        } else {
          first = "MEMFIX M2" + attempt;
          second = String(status.configProbePreHeap / 1024) + "/" + String(status.configProbePreLargest / 1024) + ">" +
              String(status.configProbePostHeap / 1024) + "/" + String(status.configProbePostLargest / 1024);
        }''', '''        } else if (page == 5) {
          first = "BYTEPROBE" + attempt;
          second = "M2 diagnostic";
        } else if (page == 6) {
          first = "B:" + (status.batchBytesValid ? String(status.batchBytes) : String("--")) + attempt;
          second = "LEN:" + (status.batchBytesValid && status.batchLength >= 0 ? String(status.batchLength) : String("?"));
        } else if (page == 7) {
          first = "TIME" + attempt;
          second = "ms:" + (status.batchBytesValid ? String(status.batchParseMs) : String("--"));
        } else {
          first = "END KB" + attempt;
          second = status.batchBytesValid ? String(status.batchEndHeap / 1024) + "/" + String(status.batchEndLargest / 1024) : "--";
        }''')
replace('  status.configProbePoolKiB = configProbeWork.configProbePoolKiB;\n', '''  status.configProbePoolKiB = configProbeWork.configProbePoolKiB;
  status.batchBytesValid = configProbeWork.batchBytesValid;
  status.batchBytes = configProbeWork.batchBytes;
  status.batchLength = configProbeWork.batchLength;
  status.batchParseMs = configProbeWork.batchParseMs;
  status.batchEndHeap = configProbeWork.batchEndHeap;
  status.batchEndLargest = configProbeWork.batchEndLargest;
''')
replace('bool cloudReadCompartmentBatch(DynamicJsonDocument& response) {', '''// Passive observer: upstream retains all timeout and short-read behavior.
class BatchCountingStream : public Stream {
  Stream& upstream_;
  uint32_t count_ = 0;
  void add(size_t n) {
    count_ = n > UINT32_MAX - count_ ? UINT32_MAX : count_ + uint32_t(n);
  }
 public:
  explicit BatchCountingStream(Stream& upstream) : upstream_(upstream) {}
  int available() override { return upstream_.available(); }
  int peek() override { return upstream_.peek(); }
  int read() override { int c = upstream_.read(); if (c >= 0) add(1); return c; }
  size_t write(uint8_t c) override { return upstream_.write(c); }
  size_t readBytes(char* buffer, size_t length) override {
    const size_t n = upstream_.readBytes(buffer, length);
    add(n);
    return n;
  }
  size_t readBytes(uint8_t* buffer, size_t length) override {
    const size_t n = upstream_.readBytes(buffer, length);
    add(n);
    return n;
  }
  uint32_t bytes() const { return count_; }
};

bool cloudReadCompartmentBatch(DynamicJsonDocument& response) {''')
replace('''      DeserializationError parseError = deserializeJson(response, http.getStream());
      configProbeWork.configProbeParse''', '''      configProbeWork.batchLength = http.getSize();
      BatchCountingStream batchStream(http.getStream());
      const uint32_t parseStart = millis();
      DeserializationError parseError = deserializeJson(response, batchStream);
      configProbeWork.batchParseMs = uint32_t(millis() - parseStart);
      configProbeWork.batchBytes = batchStream.bytes();
      configProbeWork.batchEndHeap = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
      configProbeWork.batchEndLargest = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
      configProbeWork.batchBytesValid = true;
      configProbeWork.configProbeParse''')
OUT.mkdir(exist_ok=True)
(OUT / 'SmartDose_Pi_ByteCountProbe.ino').write_text(text, encoding='utf8', newline='\n')
shutil.copyfile(BASE / 'SmartDoseGatewaySecrets.h', OUT / 'SmartDoseGatewaySecrets.h')
print('Local diagnostic derived from M2; no upload was performed.')
