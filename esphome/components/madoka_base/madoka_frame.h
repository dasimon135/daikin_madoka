#pragma once

// Argument walker for a reassembled BRC1H frame. Plain C++ with no ESPHome or
// ESP-IDF dependency on purpose, so esphome/tests/host/ can compile and run it
// on a build machine: a malformed frame reaching this code on an ESP32 is a
// crash and a reboot loop, not a failed poll.

#include <cstddef>
#include <cstdint>
#include <map>
#include <utility>
#include <vector>

namespace esphome {
namespace madoka_base {

// A reassembled frame, chunk ids already stripped:
//   byte 0      total frame size (the reassembler checks it matches)
//   byte 1      0x00 (high byte of the 24-bit command id)
//   bytes 2..3  function id, big-endian (e.g. 0x0110 sensor information)
//   bytes 4..   arguments, each <id:1><len:1><value:len>
// Same layout pymadoka-ng parses in FeatureStatus.parse().
static const size_t FRAME_HEADER_SIZE = 4;

// A length byte of 0xFF means "no value": pymadoka-ng reads it as 0, and so
// does this walker. Real units also send a plain 0 length: a VAM answers
// function 0x0050 with every argument empty, and a BRC1H without energy
// counters answers 0x0120 with an empty value.
static const uint8_t ARGUMENT_LENGTH_NONE = 0xFF;

/// One argument of a frame. `value` points into the frame and is only valid
/// while the frame is; `len` bytes may be read from it and no more. A
/// zero-length argument is reported with len == 0: callers check `len` before
/// reading, pymadoka-ng's substitution of a single 0x00 is not applied here
/// so a missing value never overwrites a real one.
struct FrameArgument {
  uint8_t id{0};
  const uint8_t *value{nullptr};
  size_t len{0};

  /// Big-endian 16-bit value. Only call when len >= 2.
  uint16_t u16() const { return static_cast<uint16_t>(value[0] << 8 | value[1]); }
};

enum class FrameArgumentResult {
  OK,         // `arg` holds the next argument, `pos` moved past it
  END,        // no more arguments
  TRUNCATED,  // the frame ends inside an argument; nothing more can be read
};

/// Read the argument starting at `pos` (FRAME_HEADER_SIZE for the first one)
/// and advance `pos` past it. Never reads outside `frame`.
inline FrameArgumentResult next_frame_argument(const std::vector<uint8_t> &frame, size_t &pos, FrameArgument &arg) {
  const size_t size = frame.size();
  if (pos >= size) {
    return FrameArgumentResult::END;
  }
  // An argument id with no length byte after it.
  if (size - pos < 2) {
    return FrameArgumentResult::TRUNCATED;
  }
  size_t len = frame[pos + 1];
  if (len == ARGUMENT_LENGTH_NONE) {
    len = 0;
  }
  // A length that runs past the end of the frame.
  if (len > size - pos - 2) {
    return FrameArgumentResult::TRUNCATED;
  }
  arg.id = frame[pos];
  arg.value = frame.data() + pos + 2;
  arg.len = len;
  pos += 2 + len;
  return FrameArgumentResult::OK;
}

/// Outdoor temperature (function 0x0110, argument 0x41), in whole degrees C.
/// Sign-magnitude, not two's complement: 0xFF means "no outdoor probe",
/// otherwise bit 7 is the sign and the low seven bits the magnitude, so
/// 0x85 = -5 C. Rule from the OpenHAB binding written by the protocol's
/// reverse engineer (openhab-addons,
/// bundles/org.openhab.binding.bluetooth.daikinmadoka,
/// GetIndoorOutoorTemperatures.java). Keep it identical to the rule in
/// pymadoka-ng. No capture below 0 C has confirmed it yet.
/// Returns false when the unit reports no reading.
inline bool decode_outdoor_temperature(uint8_t raw, int &celsius) {
  if (raw == 0xFF) {
    return false;
  }
  celsius = (raw & 0x80) ? -static_cast<int>(raw - 128) : static_cast<int>(raw);
  return true;
}

// Unit status flags carried by function 0x0100, next to the clean-filter one:
// argument 0x41 bit 2 is defrost / hot start, argument 0x42 bit 0 is setback
// running. Layout from the MIT-licensed fluppie/madoka integration
// (decoder.py, NOTIFICATION_BITS). Defrost is the bit pymadoka-ng reads, and
// was seen on during a real defrost cycle (#159).
static const uint8_t UNIT_STATUS_DEFROST = 0x41;
static const uint8_t DEFROST_BIT = 2;
static const uint8_t UNIT_STATUS_SETBACK = 0x42;
static const uint8_t SETBACK_BIT = 0;

/// Read one bit of a one-byte flag argument into `on`. Returns false, and
/// leaves `on` alone, when the argument is empty: "not reported" is not "off".
inline bool decode_flag(const FrameArgument &arg, uint8_t bit, bool &on) {
  if (arg.len < 1) {
    return false;
  }
  on = ((arg.value[0] >> bit) & 0x01) != 0;
  return true;
}

/// A whole-degree setpoint as the BRC1H stores it: 1/128 C, big-endian. Same
/// encoding for the setpoints (function 0x0040) and the setback setpoints
/// (function 0x0021).
inline void encode_setpoint(int celsius, uint8_t &hi, uint8_t &lo) {
  const uint16_t raw = static_cast<uint16_t>(celsius * 128);
  hi = static_cast<uint8_t>(raw >> 8);
  lo = static_cast<uint8_t>(raw & 0xFF);
}

/// Whether a setback setpoint may be written: only inside the limits the unit
/// reported (function 0x0021, arguments 0xA2/0xA3 lower, 0xB2/0xB3 upper), and
/// never before it reported them (-1).
inline bool setback_allowed(int celsius, int lower, int upper) {
  if (lower < 0 || upper < 0 || lower > upper) {
    return false;
  }
  return celsius >= lower && celsius <= upper;
}

/// A setpoint limit in whole degrees (1/128 C, big-endian, like the setpoints),
/// or -1 when the unit does not report it: an empty argument, or zero.
inline int decode_limit(const FrameArgument &arg) {
  if (arg.len < 2 || arg.u16() == 0) {
    return -1;
  }
  return (arg.u16() + 64) / 128;
}

/// Whether a setpoint sits inside the limits the unit reported (function
/// 0x0040, arguments 0xA2/0xA3 lower, 0xB2/0xB3 upper; -1 = not reported).
/// Unlike setback_allowed, a limit the unit did not report bounds nothing:
/// not every controller sends them, and the setpoint was writable before
/// they were read.
inline bool setpoint_allowed(int celsius, int lower, int upper) {
  return (lower < 0 || celsius >= lower) && (upper < 0 || celsius <= upper);
}

/// Function id of a frame. Only call when frame.size() >= FRAME_HEADER_SIZE.
inline uint16_t frame_function_id(const std::vector<uint8_t> &frame) {
  return static_cast<uint16_t>(frame[2] << 8 | frame[3]);
}

/// What feeding one notification to a ChunkAssembler did.
enum class ChunkResult : uint8_t {
  FRAME,      ///< a message is complete: read it with frame()
  WAITING,    ///< stored, the message is not complete yet
  TOO_SHORT,  ///< nothing behind the chunk id, discarded
  DUPLICATE,  ///< a chunk with this id is already stored, discarded
  GAP,        ///< stored, but an earlier chunk has not arrived
  ORPHAN,     ///< not a first chunk and no message is being rebuilt, discarded
};

/// Rebuilds a message from the notifications that carry it. Each one is a
/// 1-byte chunk id, counted from 0, followed by up to 19 bytes of the message,
/// whose own first byte is its total length.
class ChunkAssembler {
 public:
  ChunkResult feed(const std::vector<uint8_t> &chk) {
    this->dropped_partial_ = false;
    if (chk.size() < 2) {
      return ChunkResult::TOO_SHORT;
    }
    const uint8_t chunk_id = chk[0];
    if (chunk_id == 0) {
      // Only chunk 0 opens a message: whatever was being rebuilt will never be
      // completed, and its chunks must not end up in this one.
      this->dropped_partial_ = !this->pending_.empty();
      this->pending_.clear();
    } else if (this->pending_.empty()) {
      return ChunkResult::ORPHAN;
    } else if (this->pending_.count(chunk_id)) {
      return ChunkResult::DUPLICATE;
    }
    this->pending_[chunk_id] = chk;
    if (this->pending_.size() != (size_t) this->pending_.rbegin()->first + 1) {
      return ChunkResult::GAP;
    }
    std::vector<uint8_t> msg;
    for (const auto &entry : this->pending_) {
      msg.insert(msg.end(), entry.second.begin() + 1, entry.second.end());
    }
    if (msg[0] != msg.size()) {
      return ChunkResult::WAITING;
    }
    this->pending_.clear();
    this->frame_ = std::move(msg);
    return ChunkResult::FRAME;
  }

  /// Forget the message being rebuilt: the link dropped, the rest of it will
  /// not come.
  void reset() {
    this->pending_.clear();
    this->dropped_partial_ = false;
  }

  /// The message the last feed() completed.
  const std::vector<uint8_t> &frame() const { return this->frame_; }

  /// True when the last feed() threw away a message that was never completed.
  bool dropped_partial() const { return this->dropped_partial_; }

 protected:
  std::map<uint8_t, std::vector<uint8_t>> pending_;
  std::vector<uint8_t> frame_;
  bool dropped_partial_{false};
};

}  // namespace madoka_base
}  // namespace esphome
