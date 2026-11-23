#pragma once

// Isolated prototype. Backend MUST provide one atomically replaced, durable,
// rollback-resistant image: save returning true must guarantee that a later
// load after power loss cannot return an older image. A false save may have
// committed and therefore latches a fault. This interface has no backend.
#include <cstddef>
#include <cstdint>
#include <cstring>

static constexpr size_t JOURNAL_MAX_ENTRIES = 8;
static constexpr size_t JOURNAL_ID_BYTES = 97;
static constexpr size_t JOURNAL_SLOT_BYTES = 1 + 1 + JOURNAL_ID_BYTES + 32;
static constexpr size_t JOURNAL_IMAGE_BYTES = 8 + JOURNAL_MAX_ENTRIES * JOURNAL_SLOT_BYTES + 4;

struct JournalStore {
  virtual ~JournalStore() = default;
  virtual bool load(uint8_t* out, size_t length) = 0;
  virtual bool save(const uint8_t* data, size_t length) = 0;
};

enum class JournalBegin { Prepared, DuplicateUnknown, DuplicateCompleted, Conflict, Blocked, Invalid, StorageFault };
enum class JournalRecord { Unknown, Success, Failure, Missing, Conflict, Invalid, StorageFault };

class DurableCommandJournal {
 public:
  explicit DurableCommandJournal(JournalStore& store) : store_(store) {}

  bool open() {
    // A failed or ambiguous write cannot be cleared by calling open again.
    if (opened_) return false;
    opened_ = true;
    if (!store_.load(image_, sizeof(image_)) || !validImage()) return false;
    fault_ = false;
    for (size_t i=0;i<image_[5];++i) if (slot(i)[0] == 1) recovering_ = true;
    return true;
  }

  JournalBegin begin(const char* id, const uint8_t digest[32]) {
    if (fault_) return JournalBegin::StorageFault;
    if (!validId(id) || !digest) return JournalBegin::Invalid;
    for (size_t i=0;i<image_[5];++i) {
      const uint8_t* e=slot(i);
      if (strcmp(reinterpret_cast<const char*>(e+2),id)==0) {
        if (memcmp(e+2+JOURNAL_ID_BYTES,digest,32)!=0) return JournalBegin::Conflict;
        return e[0] == 1 ? JournalBegin::DuplicateUnknown : JournalBegin::DuplicateCompleted;
      }
    }
    for (size_t i=0;i<image_[5];++i) if (slot(i)[0] == 1) return JournalBegin::Blocked;
    if (image_[5] >= JOURNAL_MAX_ENTRIES) return JournalBegin::Blocked;
    uint8_t* e=slot(image_[5]);
    memset(e,0,JOURNAL_SLOT_BYTES); e[0]=1;
    memcpy(e+2,id,strlen(id)+1); memcpy(e+2+JOURNAL_ID_BYTES,digest,32);
    ++image_[5]; seal();
    if (!store_.save(image_,sizeof(image_))) { fault_=true; return JournalBegin::StorageFault; }
    // The only return value that permits a caller to begin actuation.
    return JournalBegin::Prepared;
  }

  JournalRecord inspect(const char* id, const uint8_t digest[32]) const {
    if (fault_) return JournalRecord::StorageFault;
    if (!validId(id) || !digest) return JournalRecord::Invalid;
    for (size_t i=0;i<image_[5];++i) {
      const uint8_t* e=slot(i);
      if (strcmp(reinterpret_cast<const char*>(e+2),id) != 0) continue;
      if (memcmp(e+2+JOURNAL_ID_BYTES,digest,32) != 0) return JournalRecord::Conflict;
      if (e[0]==1) return JournalRecord::Unknown;
      return e[1]==1 ? JournalRecord::Success : JournalRecord::Failure;
    }
    return JournalRecord::Missing;
  }

  bool finish(const char* id, const uint8_t digest[32], bool physicalResult) {
    if (fault_ || recovering_ || !validId(id) || !digest) return false;
    for (size_t i=0;i<image_[5];++i) {
      uint8_t* e=slot(i);
      if (strcmp(reinterpret_cast<const char*>(e+2),id) != 0) continue;
      if (e[0] != 1 || memcmp(e+2+JOURNAL_ID_BYTES,digest,32)!=0) return false;
      e[0]=2; e[1]=physicalResult ? 1 : 2; seal();
      if (!store_.save(image_,sizeof(image_))) { fault_=true; return false; }
      return true;
    }
    return false;
  }

 private:
  JournalStore& store_;
  uint8_t image_[JOURNAL_IMAGE_BYTES]{};
  bool opened_=false, fault_=true, recovering_=false;
  uint8_t* slot(size_t i) { return image_+8+i*JOURNAL_SLOT_BYTES; }
  const uint8_t* slot(size_t i) const { return image_+8+i*JOURNAL_SLOT_BYTES; }
  static bool validId(const char* id) {
    if (!id || !id[0]) return false;
    size_t i=0;
    for (; i<JOURNAL_ID_BYTES && id[i]; ++i) {
      unsigned char c=static_cast<unsigned char>(id[i]);
      if (!((c>='a'&&c<='z') || (c>='A'&&c<='Z') || (c>='0'&&c<='9') ||
            c=='_' || c=='-' || c==':' || c=='.')) return false;
    }
    return i>0 && i<JOURNAL_ID_BYTES;
  }
  uint32_t checksum() const {
    uint32_t h=2166136261u;
    for (size_t i=0;i<JOURNAL_IMAGE_BYTES-4;++i) { h^=image_[i]; h*=16777619u; }
    return h;
  }
  void seal() {
    uint32_t h=checksum();
    for (size_t i=0;i<4;++i) image_[JOURNAL_IMAGE_BYTES-4+i]=uint8_t(h>>(8*i));
  }
  bool validImage() const {
    if (memcmp(image_,"SDJ1",4) || image_[4]!=1 || image_[5]>JOURNAL_MAX_ENTRIES || image_[6] || image_[7]) return false;
    uint32_t saved=0;
    for (size_t i=0;i<4;++i) saved |= uint32_t(image_[JOURNAL_IMAGE_BYTES-4+i]) << (8*i);
    if (saved != checksum()) return false;
    unsigned int active=0;
    for (size_t i=0;i<JOURNAL_MAX_ENTRIES;++i) {
      const uint8_t* e=slot(i);
      if (i>=image_[5]) {
        for (size_t j=0;j<JOURNAL_SLOT_BYTES;++j) if (e[j]) return false;
        continue;
      }
      if ((e[0]!=1 && e[0]!=2) || (e[0]==1 && e[1]!=0) || (e[0]==2 && e[1]!=1 && e[1]!=2)) return false;
      if (e[0]==1 && ++active>1) return false;
      const char* id=reinterpret_cast<const char*>(e+2);
      if (!memchr(id,0,JOURNAL_ID_BYTES) || !validId(id)) return false;
      size_t len=strlen(id);
      for (size_t j=len+1;j<JOURNAL_ID_BYTES;++j) if (e[2+j]) return false;
      for (size_t j=0;j<i;++j) if (!strcmp(id,reinterpret_cast<const char*>(slot(j)+2))) return false;
    }
    return true;
  }
};
