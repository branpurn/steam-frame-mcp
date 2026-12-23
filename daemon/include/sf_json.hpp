#pragma once

#include <map>
#include <string>
#include <vector>

namespace sf {

class Json {
 public:
  enum class Type { Null, Bool, Number, String, Array, Object };

  Json() : type_(Type::Null) {}
  Json(std::nullptr_t) : type_(Type::Null) {}
  Json(bool v) : type_(Type::Bool), bool_(v) {}
  Json(int v) : type_(Type::Number), number_(static_cast<double>(v)) {}
  Json(double v) : type_(Type::Number), number_(v) {}
  Json(const char* v) : type_(Type::String), string_(v ? v : "") {}
  Json(std::string v) : type_(Type::String), string_(std::move(v)) {}

  static Json array() {
    Json j;
    j.type_ = Type::Array;
    return j;
  }
  static Json object() {
    Json j;
    j.type_ = Type::Object;
    return j;
  }

  Type type() const { return type_; }
  bool is_null() const { return type_ == Type::Null; }
  bool is_bool() const { return type_ == Type::Bool; }
  bool is_number() const { return type_ == Type::Number; }
  bool is_string() const { return type_ == Type::String; }
  bool is_array() const { return type_ == Type::Array; }
  bool is_object() const { return type_ == Type::Object; }

  bool as_bool(bool fallback = false) const { return is_bool() ? bool_ : fallback; }
  double as_number(double fallback = 0.0) const { return is_number() ? number_ : fallback; }
  int as_int(int fallback = 0) const { return is_number() ? static_cast<int>(number_) : fallback; }
  const std::string& as_string() const { return string_; }
  std::string as_string(const std::string& fallback) const {
    return is_string() ? string_ : fallback;
  }

  Json& operator[](const std::string& key);
  const Json& at(const std::string& key) const;
  bool has(const std::string& key) const;
  void set(const std::string& key, Json value);

  Json& push(Json value);
  const std::vector<Json>& items() const { return array_; }
  const std::map<std::string, Json>& fields() const { return object_; }
  size_t size() const;

  std::string dump() const;
  static Json parse(const std::string& text, std::string* error = nullptr);

 private:
  Type type_ = Type::Null;
  bool bool_ = false;
  double number_ = 0.0;
  std::string string_;
  std::vector<Json> array_;
  std::map<std::string, Json> object_;
};

Json json_rpc_result(const Json& id, Json result);
Json json_rpc_error(const Json& id, int code, const std::string& message);

}  // namespace sf
