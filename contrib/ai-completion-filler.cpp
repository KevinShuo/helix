// Unrelated surrounding code for long-file completion fixtures.
//
// ai-completion-long-context.py places a fixture between the definitions above
// and below the SPLIT marker. Nothing here may solve or resemble a fixture task.
#include <cstddef>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace telemetry {

enum class Level { Trace, Info, Warning, Error };

struct Record {
    std::uint64_t timestamp_us = 0;
    Level level = Level::Info;
    std::string channel;
    std::string text;
};

inline const char* level_name(Level level) {
    switch (level) {
    case Level::Trace: return "trace";
    case Level::Info: return "info";
    case Level::Warning: return "warning";
    case Level::Error: return "error";
    }
    return "unknown";
}

// Fixed-capacity history of the most recent records. Old entries are replaced.
class RecordRing {
public:
    explicit RecordRing(std::size_t capacity) : slots_(capacity) {}

    void push(Record record) {
        if (slots_.empty()) {
            return;
        }
        slots_[next_] = std::move(record);
        next_ = next_ + 1 == slots_.size() ? 0 : next_ + 1;
        if (count_ < slots_.size()) {
            ++count_;
        }
    }

    std::size_t size() const { return count_; }
    bool empty() const { return count_ == 0; }

    // Index 0 is the oldest retained record.
    const Record& at(std::size_t index) const {
        const std::size_t first = count_ < slots_.size() ? 0 : next_;
        std::size_t slot = first + index;
        if (slot >= slots_.size()) {
            slot -= slots_.size();
        }
        return slots_[slot];
    }

    void clear() {
        next_ = 0;
        count_ = 0;
    }

private:
    std::vector<Record> slots_;
    std::size_t next_ = 0;
    std::size_t count_ = 0;
};

// Split "channel: text" once. Lines without a separator keep an empty channel.
inline Record parse_line(const std::string& line, std::uint64_t timestamp_us) {
    Record record;
    record.timestamp_us = timestamp_us;
    const std::size_t separator = line.find(": ");
    if (separator == std::string::npos) {
        record.text = line;
        return record;
    }
    record.channel = line.substr(0, separator);
    record.text = line.substr(separator + 2);
    if (record.channel == "panic" || record.channel == "fatal") {
        record.level = Level::Error;
    } else if (record.channel == "deprecated") {
        record.level = Level::Warning;
    }
    return record;
}

inline std::vector<std::string> split_fields(const std::string& row, char delimiter) {
    std::vector<std::string> fields;
    std::string current;
    bool quoted = false;
    for (char ch : row) {
        if (ch == '"') {
            quoted = !quoted;
        } else if (ch == delimiter && !quoted) {
            fields.push_back(current);
            current.clear();
        } else {
            current.push_back(ch);
        }
    }
    fields.push_back(current);
    return fields;
}

class ChannelFilter {
public:
    void mute(const std::string& channel) {
        if (!is_muted(channel)) {
            muted_.push_back(channel);
        }
    }

    void unmute(const std::string& channel) {
        for (std::size_t i = 0; i < muted_.size(); ++i) {
            if (muted_[i] == channel) {
                muted_.erase(muted_.begin() + static_cast<std::ptrdiff_t>(i));
                return;
            }
        }
    }

    bool is_muted(const std::string& channel) const {
        for (const std::string& name : muted_) {
            if (name == channel) {
                return true;
            }
        }
        return false;
    }

    bool accepts(const Record& record, Level minimum) const {
        return static_cast<int>(record.level) >= static_cast<int>(minimum)
            && !is_muted(record.channel);
    }

private:
    std::vector<std::string> muted_;
};

inline std::string format_timestamp(std::uint64_t timestamp_us) {
    const std::uint64_t total_ms = timestamp_us / 1000;
    const std::uint64_t ms = total_ms % 1000;
    const std::uint64_t seconds = (total_ms / 1000) % 60;
    const std::uint64_t minutes = total_ms / 60000;
    std::string out = std::to_string(minutes);
    out.push_back(':');
    if (seconds < 10) {
        out.push_back('0');
    }
    out += std::to_string(seconds);
    out.push_back('.');
    if (ms < 100) {
        out.push_back('0');
    }
    if (ms < 10) {
        out.push_back('0');
    }
    out += std::to_string(ms);
    return out;
}

inline std::string render(const Record& record) {
    std::string out = format_timestamp(record.timestamp_us);
    out += " [";
    out += level_name(record.level);
    out += "] ";
    if (!record.channel.empty()) {
        out += record.channel;
        out += ": ";
    }
    out += record.text;
    return out;
}

inline std::vector<std::string> render_visible(
    const RecordRing& ring,
    const ChannelFilter& filter,
    Level minimum
) {
    std::vector<std::string> lines;
    for (std::size_t i = 0; i < ring.size(); ++i) {
        const Record& record = ring.at(i);
        if (filter.accepts(record, minimum)) {
            lines.push_back(render(record));
        }
    }
    return lines;
}

struct ChannelTotals {
    std::string channel;
    std::size_t records = 0;
    std::size_t errors = 0;
};

inline std::vector<ChannelTotals> totals_by_channel(const RecordRing& ring) {
    std::vector<ChannelTotals> totals;
    for (std::size_t i = 0; i < ring.size(); ++i) {
        const Record& record = ring.at(i);
        ChannelTotals* entry = nullptr;
        for (ChannelTotals& candidate : totals) {
            if (candidate.channel == record.channel) {
                entry = &candidate;
                break;
            }
        }
        if (entry == nullptr) {
            totals.push_back(ChannelTotals{record.channel, 0, 0});
            entry = &totals.back();
        }
        ++entry->records;
        if (record.level == Level::Error) {
            ++entry->errors;
        }
    }
    return totals;
}

}  // namespace telemetry

// SPLIT

namespace telemetry_export {

inline std::string escape_field(const std::string& value) {
    bool needs_quotes = false;
    for (char ch : value) {
        if (ch == ',' || ch == '"' || ch == '\n') {
            needs_quotes = true;
            break;
        }
    }
    if (!needs_quotes) {
        return value;
    }
    std::string out = "\"";
    for (char ch : value) {
        if (ch == '"') {
            out.push_back('"');
        }
        out.push_back(ch);
    }
    out.push_back('"');
    return out;
}

inline std::string join_row(const std::vector<std::string>& fields) {
    std::string row;
    for (std::size_t i = 0; i < fields.size(); ++i) {
        if (i != 0) {
            row.push_back(',');
        }
        row += escape_field(fields[i]);
    }
    return row;
}

struct Column {
    std::string title;
    std::size_t width = 0;
};

inline std::vector<Column> measure_columns(
    const std::vector<std::string>& titles,
    const std::vector<std::vector<std::string>>& rows
) {
    std::vector<Column> columns;
    for (const std::string& title : titles) {
        columns.push_back(Column{title, title.size()});
    }
    for (const std::vector<std::string>& row : rows) {
        for (std::size_t i = 0; i < row.size() && i < columns.size(); ++i) {
            if (row[i].size() > columns[i].width) {
                columns[i].width = row[i].size();
            }
        }
    }
    return columns;
}

inline std::string pad_right(const std::string& value, std::size_t width) {
    std::string out = value;
    while (out.size() < width) {
        out.push_back(' ');
    }
    return out;
}

}  // namespace telemetry_export
