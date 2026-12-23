#include "sf_json.hpp"

#include <cctype>
#include <cmath>
#include <cstdio>
#include <sstream>

namespace sf {
namespace {

const Json kNull{};

void skip_ws(const std::string& s, size_t& i) {
  while (i < s.size() && std::isspace(static_cast<unsigned char>(s[i]))) {
    ++i;
  }
}

bool parse_value(const std::string& s, size_t& i, Json& out, std::string* error);

bool parse_string(const std::string& s, size_t& i, std::string& out, std::string* error) {
  if (i >= s.size() || s[i] != '"') {
    if (error) *error = "expected string";
    return false;
  }
  ++i;
  out.clear();
  while (i < s.size()) {
    const char c = s[i++];
    if (c == '"') {
      return true;
    }
    if (c == '\\') {
      if (i >= s.size()) {
        if (error) *error = "unterminated escape";
        return false;
      }
      const char e = s[i++];
      switch (e) {
        case '"':
        case '\\':
        case '/':
          out.push_back(e);
          break;
        case 'b':
          out.push_back('\b');
          break;
        case 'f':
          out.push_back('\f');
          break;
        case 'n':
          out.push_back('\n');
          break;
        case 'r':
          out.push_back('\r');
          break;
        case 't':
          out.push_back('\t');
          break;
        case 'u': {
          if (i + 4 > s.size()) {
            if (error) *error = "bad unicode escape";
            return false;
          }
          unsigned code = 0;
          for (int k = 0; k < 4; ++k) {
            const char h = s[i++];
            code <<= 4;
            if (h >= '0' && h <= '9')
              code |= static_cast<unsigned>(h - '0');
            else if (h >= 'a' && h <= 'f')
              code |= static_cast<unsigned>(h - 'a' + 10);
            else if (h >= 'A' && h <= 'F')
              code |= static_cast<unsigned>(h - 'A' + 10);
            else {
              if (error) *error = "bad unicode escape";
              return false;
            }
          }
          if (code < 0x80) {
            out.push_back(static_cast<char>(code));
          } else if (code < 0x800) {
            out.push_back(static_cast<char>(0xC0 | (code >> 6)));
            out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
          } else {
            out.push_back(static_cast<char>(0xE0 | (code >> 12)));
            out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
          }
          break;
        }
        default:
          if (error) *error = "bad escape";
          return false;
      }
    } else {
      out.push_back(c);
    }
  }
  if (error) *error = "unterminated string";
  return false;
}

bool parse_number(const std::string& s, size_t& i, Json& out, std::string* error) {
  const size_t start = i;
  if (i < s.size() && s[i] == '-') ++i;
  if (i >= s.size() || !std::isdigit(static_cast<unsigned char>(s[i]))) {
    if (error) *error = "bad number";
    return false;
  }
  if (s[i] == '0') {
    ++i;
  } else {
    while (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i]))) ++i;
  }
  if (i < s.size() && s[i] == '.') {
    ++i;
    if (i >= s.size() || !std::isdigit(static_cast<unsigned char>(s[i]))) {
      if (error) *error = "bad number";
      return false;
    }
    while (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i]))) ++i;
  }
  if (i < s.size() && (s[i] == 'e' || s[i] == 'E')) {
    ++i;
    if (i < s.size() && (s[i] == '+' || s[i] == '-')) ++i;
    if (i >= s.size() || !std::isdigit(static_cast<unsigned char>(s[i]))) {
      if (error) *error = "bad number";
      return false;
    }
    while (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i]))) ++i;
  }
  try {
    out = Json(std::stod(s.substr(start, i - start)));
  } catch (...) {
    if (error) *error = "bad number";
    return false;
  }
  return true;
}

bool parse_array(const std::string& s, size_t& i, Json& out, std::string* error) {
  ++i;  // [
  out = Json::array();
  skip_ws(s, i);
  if (i < s.size() && s[i] == ']') {
    ++i;
    return true;
  }
  while (i < s.size()) {
    Json item;
    if (!parse_value(s, i, item, error)) return false;
    out.push(std::move(item));
    skip_ws(s, i);
    if (i < s.size() && s[i] == ',') {
      ++i;
      skip_ws(s, i);
      continue;
    }
    if (i < s.size() && s[i] == ']') {
      ++i;
      return true;
    }
    if (error) *error = "expected comma or ]";
    return false;
  }
  if (error) *error = "unterminated array";
  return false;
}

bool parse_object(const std::string& s, size_t& i, Json& out, std::string* error) {
  ++i;  // {
  out = Json::object();
  skip_ws(s, i);
  if (i < s.size() && s[i] == '}') {
    ++i;
    return true;
  }
  while (i < s.size()) {
    skip_ws(s, i);
    std::string key;
    if (!parse_string(s, i, key, error)) return false;
    skip_ws(s, i);
    if (i >= s.size() || s[i] != ':') {
      if (error) *error = "expected :";
      return false;
    }
    ++i;
    Json value;
    if (!parse_value(s, i, value, error)) return false;
    out.set(key, std::move(value));
    skip_ws(s, i);
    if (i < s.size() && s[i] == ',') {
      ++i;
      continue;
    }
    if (i < s.size() && s[i] == '}') {
      ++i;
      return true;
    }
    if (error) *error = "expected comma or }";
    return false;
  }
  if (error) *error = "unterminated object";
  return false;
}

bool parse_value(const std::string& s, size_t& i, Json& out, std::string* error) {
  skip_ws(s, i);
  if (i >= s.size()) {
    if (error) *error = "unexpected end";
    return false;
  }
  const char c = s[i];
  if (c == '"') {
    std::string str;
    if (!parse_string(s, i, str, error)) return false;
    out = Json(std::move(str));
    return true;
  }
  if (c == '{') return parse_object(s, i, out, error);
  if (c == '[') return parse_array(s, i, out, error);
  if (c == '-' || std::isdigit(static_cast<unsigned char>(c))) {
    return parse_number(s, i, out, error);
  }
  if (s.compare(i, 4, "true") == 0) {
    i += 4;
    out = Json(true);
    return true;
  }
  if (s.compare(i, 5, "false") == 0) {
    i += 5;
    out = Json(false);
    return true;
  }
  if (s.compare(i, 4, "null") == 0) {
    i += 4;
    out = Json(nullptr);
    return true;
  }
  if (error) *error = "unexpected token";
  return false;
}

void dump_string(const std::string& s, std::string& out) {
  out.push_back('"');
  for (unsigned char c : s) {
    switch (c) {
      case '"':
        out += "\\\"";
        break;
      case '\\':
        out += "\\\\";
        break;
      case '\b':
        out += "\\b";
        break;
      case '\f':
        out += "\\f";
        break;
      case '\n':
        out += "\\n";
        break;
      case '\r':
        out += "\\r";
        break;
      case '\t':
        out += "\\t";
        break;
      default:
        if (c < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x", c);
          out += buf;
        } else {
          out.push_back(static_cast<char>(c));
        }
    }
  }
  out.push_back('"');
}

void dump_into(const Json& j, std::string& out) {
  switch (j.type()) {
    case Json::Type::Null:
      out += "null";
      break;
    case Json::Type::Bool:
      out += j.as_bool() ? "true" : "false";
      break;
    case Json::Type::Number: {
      const double n = j.as_number();
      char buf[64];
      if (std::isfinite(n) && std::floor(n) == n && std::fabs(n) < 1e15) {
        std::snprintf(buf, sizeof(buf), "%.0f", n);
      } else {
        std::snprintf(buf, sizeof(buf), "%.9g", n);
      }
      out += buf;
      break;
    }
    case Json::Type::String:
      dump_string(j.as_string(), out);
      break;
    case Json::Type::Array: {
      out.push_back('[');
      const auto& items = j.items();
      for (size_t i = 0; i < items.size(); ++i) {
        if (i) out.push_back(',');
        dump_into(items[i], out);
      }
      out.push_back(']');
      break;
    }
    case Json::Type::Object: {
      out.push_back('{');
      bool first = true;
      for (const auto& kv : j.fields()) {
        if (!first) out.push_back(',');
        first = false;
        dump_string(kv.first, out);
        out.push_back(':');
        dump_into(kv.second, out);
      }
      out.push_back('}');
      break;
    }
  }
}

}  // namespace

Json& Json::operator[](const std::string& key) {
  if (type_ != Type::Object) {
    type_ = Type::Object;
    object_.clear();
  }
  return object_[key];
}

const Json& Json::at(const std::string& key) const {
  if (type_ != Type::Object) return kNull;
  auto it = object_.find(key);
  if (it == object_.end()) return kNull;
  return it->second;
}

bool Json::has(const std::string& key) const {
  return type_ == Type::Object && object_.find(key) != object_.end();
}

void Json::set(const std::string& key, Json value) {
  if (type_ != Type::Object) {
    type_ = Type::Object;
    object_.clear();
  }
  object_[key] = std::move(value);
}

Json& Json::push(Json value) {
  if (type_ != Type::Array) {
    type_ = Type::Array;
    array_.clear();
  }
  array_.push_back(std::move(value));
  return array_.back();
}

size_t Json::size() const {
  if (type_ == Type::Array) return array_.size();
  if (type_ == Type::Object) return object_.size();
  return 0;
}

std::string Json::dump() const {
  std::string out;
  dump_into(*this, out);
  return out;
}

Json Json::parse(const std::string& text, std::string* error) {
  size_t i = 0;
  Json out;
  if (!parse_value(text, i, out, error)) {
    return Json(nullptr);
  }
  skip_ws(text, i);
  if (i != text.size()) {
    if (error) *error = "trailing data";
    return Json(nullptr);
  }
  return out;
}

Json json_rpc_result(const Json& id, Json result) {
  Json msg = Json::object();
  msg.set("jsonrpc", Json("2.0"));
  msg.set("id", id);
  msg.set("result", std::move(result));
  return msg;
}

Json json_rpc_error(const Json& id, int code, const std::string& message) {
  Json err = Json::object();
  err.set("code", Json(code));
  err.set("message", Json(message));
  Json msg = Json::object();
  msg.set("jsonrpc", Json("2.0"));
  msg.set("id", id);
  msg.set("error", std::move(err));
  return msg;
}

}  // namespace sf
