#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include "durable_command_journal.h"

struct FakeStore : JournalStore {
  uint8_t data[JOURNAL_IMAGE_BYTES]{};
  bool failLoad = false, failSave = false, persistOnFailure = false;
  int writes = 0;
  bool load(uint8_t* out, size_t length) override {
    if (failLoad || length != sizeof(data)) return false;
    memcpy(out, data, sizeof(data)); return true;
  }
  bool save(const uint8_t* in, size_t length) override {
    ++writes;
    if (length != sizeof(data)) return false;
    if (!failSave || persistOnFailure) memcpy(data, in, sizeof(data));
    return !failSave;
  }
};

static uint32_t checksum(const uint8_t* data, size_t n) {
  uint32_t value=2166136261u;
  for(size_t i=0;i<n;i++) { value^=data[i]; value*=16777619u; }
  return value;
}
static void seal(FakeStore& store) {
  uint32_t value=checksum(store.data,JOURNAL_IMAGE_BYTES-4);
  for (int i=0;i<4;i++) store.data[JOURNAL_IMAGE_BYTES-4+i]=uint8_t(value>>(8*i));
}
static void provision(FakeStore& store) {
  memset(store.data,0,sizeof(store.data)); memcpy(store.data,"SDJ1",4);
  store.data[4]=1; seal(store);
}
static void digest(uint8_t* out, uint8_t value) { memset(out,value,32); }

int main() {
  uint8_t a[32], b[32]; digest(a,1); digest(b,2);
  FakeStore blank;
  DurableCommandJournal notProvisioned(blank);
  assert(!notProvisioned.open());
  assert(notProvisioned.begin("a",a)==JournalBegin::StorageFault);
  assert(blank.writes==0);

  FakeStore s; provision(s);
  DurableCommandJournal j(s); assert(j.open());
  assert(j.begin("id-a",a)==JournalBegin::Prepared);
  assert(j.begin("id-a",a)==JournalBegin::DuplicateUnknown);
  assert(j.begin("id-a",b)==JournalBegin::Conflict);
  assert(j.begin("id-b",b)==JournalBegin::Blocked);
  assert(j.finish("id-b",b,true)==false);
  assert(j.finish("id-a",a,true));
  assert(j.begin("id-a",a)==JournalBegin::DuplicateCompleted);
  assert(j.inspect("id-a",a)==JournalRecord::Success);
  assert(j.inspect("id-a",b)==JournalRecord::Conflict);
  assert(j.inspect("missing",a)==JournalRecord::Missing);
  assert(j.begin("id-b",b)==JournalBegin::Prepared);

  DurableCommandJournal restarted(s); assert(restarted.open());
  assert(restarted.begin("id-a",a)==JournalBegin::DuplicateCompleted);
  assert(restarted.begin("id-b",b)==JournalBegin::DuplicateUnknown);
  assert(restarted.inspect("id-b",b)==JournalRecord::Unknown);
  assert(restarted.begin("id-c",a)==JournalBegin::Blocked);
  assert(!restarted.finish("id-b",b,true)); // unknown after reboot; do not infer outcome

  FakeStore corrupt; provision(corrupt); corrupt.data[20]^=1;
  DurableCommandJournal c(corrupt); assert(!c.open());
  assert(c.begin("x",a)==JournalBegin::StorageFault && corrupt.writes==0);
  FakeStore malformed; provision(malformed); malformed.data[5]=255; seal(malformed);
  DurableCommandJournal m(malformed); assert(!m.open());
  FakeStore unreadable; provision(unreadable); unreadable.failLoad=true;
  DurableCommandJournal l(unreadable); assert(!l.open());

  FakeStore failed; provision(failed); DurableCommandJournal f(failed); assert(f.open());
  failed.failSave=true;
  assert(f.begin("new",a)==JournalBegin::StorageFault);
  assert(f.begin("another",a)==JournalBegin::StorageFault);
  FakeStore ambiguous; provision(ambiguous); DurableCommandJournal q(ambiguous); assert(q.open());
  ambiguous.failSave=true; ambiguous.persistOnFailure=true;
  assert(q.begin("uncertain",a)==JournalBegin::StorageFault);
  ambiguous.failSave=false; DurableCommandJournal rr(ambiguous); assert(rr.open());
  assert(rr.begin("uncertain",a)==JournalBegin::DuplicateUnknown);
  assert(rr.begin("other",a)==JournalBegin::Blocked);

  FakeStore endFailure; provision(endFailure); DurableCommandJournal ef(endFailure); assert(ef.open());
  assert(ef.begin("dose",a)==JournalBegin::Prepared);
  endFailure.failSave=true;
  assert(!ef.finish("dose",a,true));
  assert(ef.begin("another",a)==JournalBegin::StorageFault);
  endFailure.failSave=false; DurableCommandJournal efReload(endFailure); assert(efReload.open());
  assert(efReload.begin("dose",a)==JournalBegin::DuplicateUnknown);
  assert(efReload.begin("another",a)==JournalBegin::Blocked);

  FakeStore endCommitted; provision(endCommitted); DurableCommandJournal ec(endCommitted); assert(ec.open());
  assert(ec.begin("dose",a)==JournalBegin::Prepared);
  endCommitted.failSave=true; endCommitted.persistOnFailure=true;
  assert(!ec.finish("dose",a,true));
  endCommitted.failSave=false; DurableCommandJournal ecReload(endCommitted); assert(ecReload.open());
  assert(ecReload.begin("dose",a)==JournalBegin::DuplicateCompleted);
  assert(ecReload.inspect("dose",a)==JournalRecord::Success);

  // Any single-byte change to a valid initialized image must fail checksum.
  for(size_t i=0;i<JOURNAL_IMAGE_BYTES;i++) {
    FakeStore flipped; provision(flipped); flipped.data[i]^=0x01;
    DurableCommandJournal bad(flipped); assert(!bad.open());
  }

  // Even a checksummed image must obey structural constraints.
  FakeStore badTail; provision(badTail); badTail.data[8]=1; seal(badTail);
  DurableCommandJournal bt(badTail); assert(!bt.open());

  FakeStore capacity; provision(capacity); DurableCommandJournal full(capacity); assert(full.open());
  for(int i=0;i<8;i++){char id[8]; std::snprintf(id,sizeof(id),"id-%d",i); assert(full.begin(id,a)==JournalBegin::Prepared);assert(full.finish(id,a,false));}
  int before=capacity.writes;
  assert(full.begin("id-9",a)==JournalBegin::Blocked && capacity.writes==before);
  assert(full.begin("id-0",a)==JournalBegin::DuplicateCompleted);
  assert(full.inspect("id-0",a)==JournalRecord::Failure);
  assert(full.begin("bad/unsafe",a)==JournalBegin::Invalid);
  std::puts("durable journal prototype passed");
}
