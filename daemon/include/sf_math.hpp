#pragma once

#include <cmath>
#include <cstdint>

namespace sf {

struct Vec2 {
  float x = 0.f;
  float y = 0.f;
};

struct Vec3 {
  float x = 0.f;
  float y = 0.f;
  float z = 0.f;
};

struct Quat {
  float w = 1.f;
  float x = 0.f;
  float y = 0.f;
  float z = 0.f;
};

// OpenVR HmdMatrix34_t layout: row-major 3x4, translation in column 3.
struct Mat34 {
  float m[3][4] = {{1, 0, 0, 0}, {0, 1, 0, 0}, {0, 0, 1, 0}};
};

inline Vec3 operator+(Vec3 a, Vec3 b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline Vec3 operator-(Vec3 a, Vec3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline Vec3 operator*(Vec3 a, float s) { return {a.x * s, a.y * s, a.z * s}; }
inline Vec3 operator*(float s, Vec3 a) { return a * s; }

inline float dot(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }

inline Vec3 cross(Vec3 a, Vec3 b) {
  return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}

inline float length(Vec3 v) { return std::sqrt(dot(v, v)); }

inline Vec3 normalize(Vec3 v) {
  const float len = length(v);
  if (len < 1e-8f) {
    return {0.f, 0.f, -1.f};
  }
  return v * (1.f / len);
}

inline float clampf(float v, float lo, float hi) {
  return v < lo ? lo : (v > hi ? hi : v);
}

inline float lerpf(float a, float b, float t) { return a + (b - a) * t; }

inline Vec3 lerp(Vec3 a, Vec3 b, float t) {
  return {lerpf(a.x, b.x, t), lerpf(a.y, b.y, t), lerpf(a.z, b.z, t)};
}

// Smoothstep ease-in-out on [0,1].
inline float ease_in_out(float t) {
  t = clampf(t, 0.f, 1.f);
  return t * t * (3.f - 2.f * t);
}

inline Vec3 mat_translation(const Mat34& m) { return {m.m[0][3], m.m[1][3], m.m[2][3]}; }

inline bool mat_nearly_equal(const Mat34& a, const Mat34& b, float eps = 5e-4f) {
  for (int r = 0; r < 3; ++r) {
    for (int c = 0; c < 4; ++c) {
      if (std::fabs(a.m[r][c] - b.m[r][c]) > eps) return false;
    }
  }
  return true;
}

inline Vec3 mat_axis_x(const Mat34& m) { return {m.m[0][0], m.m[1][0], m.m[2][0]}; }
inline Vec3 mat_axis_y(const Mat34& m) { return {m.m[0][1], m.m[1][1], m.m[2][1]}; }
inline Vec3 mat_axis_z(const Mat34& m) { return {m.m[0][2], m.m[1][2], m.m[2][2]}; }

// OpenVR HMD and controller poses look down local -Z (laser aim is -Z).
inline Vec3 hmd_forward(const Mat34& m) { return normalize(mat_axis_z(m) * -1.f); }
inline Vec3 controller_forward(const Mat34& m) { return hmd_forward(m); }
inline Vec3 hmd_up(const Mat34& m) { return normalize(mat_axis_y(m)); }
inline Vec3 hmd_right(const Mat34& m) { return normalize(mat_axis_x(m)); }

inline Quat mat_to_quat(const Mat34& m) {
  const float m00 = m.m[0][0], m01 = m.m[0][1], m02 = m.m[0][2];
  const float m10 = m.m[1][0], m11 = m.m[1][1], m12 = m.m[1][2];
  const float m20 = m.m[2][0], m21 = m.m[2][1], m22 = m.m[2][2];
  Quat q;
  const float tr = m00 + m11 + m22;
  if (tr > 0.f) {
    const float s = std::sqrt(tr + 1.f) * 2.f;
    q.w = 0.25f * s;
    q.x = (m21 - m12) / s;
    q.y = (m02 - m20) / s;
    q.z = (m10 - m01) / s;
  } else if (m00 > m11 && m00 > m22) {
    const float s = std::sqrt(1.f + m00 - m11 - m22) * 2.f;
    q.w = (m21 - m12) / s;
    q.x = 0.25f * s;
    q.y = (m01 + m10) / s;
    q.z = (m02 + m20) / s;
  } else if (m11 > m22) {
    const float s = std::sqrt(1.f + m11 - m00 - m22) * 2.f;
    q.w = (m02 - m20) / s;
    q.x = (m01 + m10) / s;
    q.y = 0.25f * s;
    q.z = (m12 + m21) / s;
  } else {
    const float s = std::sqrt(1.f + m22 - m00 - m11) * 2.f;
    q.w = (m10 - m01) / s;
    q.x = (m02 + m20) / s;
    q.y = (m12 + m21) / s;
    q.z = 0.25f * s;
  }
  return q;
}

// OpenVR SetOverlayTransformAbsolute overlay local space:
// +X right, +Y up, +Z faces the viewer (from the overlay toward the HMD).
// SetOverlayRaw row 0 is the top of the image (x=0 left, y=0 top).
inline Vec3 overlay_front_normal(const Mat34& m) { return normalize(mat_axis_z(m)); }

inline bool overlay_front_faces_hmd(const Mat34& overlay, Vec3 hmd_pos) {
  const Vec3 overlay_pos = mat_translation(overlay);
  return dot(overlay_front_normal(overlay), hmd_pos - overlay_pos) > 0.f;
}

inline bool overlay_basis_is_right_handed(const Mat34& m) {
  const Vec3 x = mat_axis_x(m);
  const Vec3 y = mat_axis_y(m);
  const Vec3 z = mat_axis_z(m);
  const Vec3 c = cross(x, y);
  return dot(c, z) > 0.9f;
}

// Billboard overlay so +Z faces the HMD, +Y is world up, and +X is the wearer's right.
inline Mat34 billboard_facing_hmd(Vec3 overlay_pos, Vec3 hmd_pos) {
  Vec3 to_hmd = hmd_pos - overlay_pos;
  if (length(to_hmd) < 1e-5f) {
    to_hmd = {0.f, 0.f, 1.f};
  }
  const Vec3 z_axis = normalize(to_hmd);
  Vec3 world_up{0.f, 1.f, 0.f};
  Vec3 x_axis = cross(world_up, z_axis);
  if (length(x_axis) < 1e-4f) {
    world_up = {0.f, 0.f, 1.f};
    x_axis = cross(world_up, z_axis);
  }
  x_axis = normalize(x_axis);
  const Vec3 y_axis = normalize(cross(z_axis, x_axis));
  Mat34 out;
  out.m[0][0] = x_axis.x;
  out.m[1][0] = x_axis.y;
  out.m[2][0] = x_axis.z;
  out.m[0][1] = y_axis.x;
  out.m[1][1] = y_axis.y;
  out.m[2][1] = y_axis.z;
  out.m[0][2] = z_axis.x;
  out.m[1][2] = z_axis.y;
  out.m[2][2] = z_axis.z;
  out.m[0][3] = overlay_pos.x;
  out.m[1][3] = overlay_pos.y;
  out.m[2][3] = overlay_pos.z;
  return out;
}

inline Mat34 identity_at(Vec3 p) {
  Mat34 m;
  m.m[0][3] = p.x;
  m.m[1][3] = p.y;
  m.m[2][3] = p.z;
  return m;
}

// Controller device-to-absolute pose: local -Z aims along `forward`.
inline Mat34 controller_aim_pose(Vec3 origin, Vec3 forward) {
  return billboard_facing_hmd(origin, origin - forward);
}

inline Quat quat_mul(Quat a, Quat b) {
  Quat q;
  q.w = a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z;
  q.x = a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y;
  q.y = a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x;
  q.z = a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w;
  return q;
}

// Intrinsic XYZ Euler degrees (roll, pitch, yaw) to quaternion [w, x, y, z].
inline Quat quat_from_euler_deg(float rx, float ry, float rz) {
  const float deg2rad = 0.017453292519943295f;
  const float hx = rx * deg2rad * 0.5f;
  const float hy = ry * deg2rad * 0.5f;
  const float hz = rz * deg2rad * 0.5f;
  const Quat qx{std::cos(hx), std::sin(hx), 0.f, 0.f};
  const Quat qy{std::cos(hy), 0.f, std::sin(hy), 0.f};
  const Quat qz{std::cos(hz), 0.f, 0.f, std::sin(hz)};
  return quat_mul(quat_mul(qz, qy), qx);
}

inline Mat34 quat_to_mat(Quat q, Vec3 translation = {}) {
  Mat34 m;
  const float xx = q.x * q.x;
  const float yy = q.y * q.y;
  const float zz = q.z * q.z;
  const float xy = q.x * q.y;
  const float xz = q.x * q.z;
  const float yz = q.y * q.z;
  const float wx = q.w * q.x;
  const float wy = q.w * q.y;
  const float wz = q.w * q.z;
  m.m[0][0] = 1.f - 2.f * (yy + zz);
  m.m[0][1] = 2.f * (xy - wz);
  m.m[0][2] = 2.f * (xz + wy);
  m.m[1][0] = 2.f * (xy + wz);
  m.m[1][1] = 1.f - 2.f * (xx + zz);
  m.m[1][2] = 2.f * (yz - wx);
  m.m[2][0] = 2.f * (xz - wy);
  m.m[2][1] = 2.f * (yz + wx);
  m.m[2][2] = 1.f - 2.f * (xx + yy);
  m.m[0][3] = translation.x;
  m.m[1][3] = translation.y;
  m.m[2][3] = translation.z;
  return m;
}

inline Mat34 mat_from_origin_rotate_xyz(Vec3 origin, float rx_deg, float ry_deg, float rz_deg) {
  return quat_to_mat(quat_from_euler_deg(rx_deg, ry_deg, rz_deg), origin);
}

// Rigid 3x4 composition: apply `b` (local) then `a` (world). C = A * B.
inline Mat34 mat_mul(const Mat34& a, const Mat34& b) {
  Mat34 c;
  for (int r = 0; r < 3; ++r) {
    for (int col = 0; col < 3; ++col) {
      c.m[r][col] = a.m[r][0] * b.m[0][col] + a.m[r][1] * b.m[1][col] + a.m[r][2] * b.m[2][col];
    }
    c.m[r][3] =
        a.m[r][0] * b.m[0][3] + a.m[r][1] * b.m[1][3] + a.m[r][2] * b.m[2][3] + a.m[r][3];
  }
  return c;
}

constexpr float kDegToRad = 0.017453292519943295f;
constexpr float kRadToDeg = 57.29577951308232f;

inline Quat quat_conj(Quat q) { return {q.w, -q.x, -q.y, -q.z}; }

inline Vec3 quat_rotate(Quat q, Vec3 v) {
  const Quat p{0.f, v.x, v.y, v.z};
  const Quat r = quat_mul(quat_mul(q, p), quat_conj(q));
  return {r.x, r.y, r.z};
}

inline Quat quat_normalize(Quat q) {
  const float n = std::sqrt(q.w * q.w + q.x * q.x + q.y * q.y + q.z * q.z);
  if (n < 1e-8f) return {1.f, 0.f, 0.f, 0.f};
  const float inv = 1.f / n;
  return {q.w * inv, q.x * inv, q.y * inv, q.z * inv};
}

inline float quat_angle_between(Quat a, Quat b) {
  const Quat d = quat_mul(quat_normalize(b), quat_conj(quat_normalize(a)));
  const float w = clampf(std::fabs(d.w), 0.f, 1.f);
  return 2.f * std::acos(w);
}

// Rotate `v` around +Y by `yaw` radians: x' = x cos - z sin, z' = x sin + z cos.
inline Vec3 rotate_yaw(Vec3 v, float yaw) {
  const float c = std::cos(yaw);
  const float s = std::sin(yaw);
  return {v.x * c - v.z * s, v.y, v.x * s + v.z * c};
}

// Yaw of an OpenVR forward vector (local -Z): 0 when looking down world -Z.
inline float yaw_from_forward(Vec3 f) { return std::atan2(f.x, -f.z); }

inline float wrap_angle_rad(float a) {
  while (a > 3.14159265358979323846f) a -= 6.28318530717958647692f;
  while (a < -3.14159265358979323846f) a += 6.28318530717958647692f;
  return a;
}

inline float angle_diff_rad(float a, float b) { return wrap_angle_rad(a - b); }

inline float lerp_angle_rad(float a, float b, float t) {
  return a + angle_diff_rad(b, a) * t;
}

// Horizon-locked yaw pose: +Y world up, local -Z along yaw-only forward.
inline Mat34 yaw_horizon_mat(Vec3 origin, float yaw) {
  const float c = std::cos(yaw);
  const float s = std::sin(yaw);
  Mat34 m;
  m.m[0][0] = c;
  m.m[1][0] = 0.f;
  m.m[2][0] = s;
  m.m[0][1] = 0.f;
  m.m[1][1] = 1.f;
  m.m[2][1] = 0.f;
  m.m[0][2] = -s;
  m.m[1][2] = 0.f;
  m.m[2][2] = c;
  m.m[0][3] = origin.x;
  m.m[1][3] = origin.y;
  m.m[2][3] = origin.z;
  return m;
}

inline Mat34 mat_inverse_rigid(const Mat34& a) {
  Mat34 inv;
  for (int r = 0; r < 3; ++r) {
    for (int c = 0; c < 3; ++c) inv.m[r][c] = a.m[c][r];
  }
  const Vec3 t = mat_translation(a);
  inv.m[0][3] = -(inv.m[0][0] * t.x + inv.m[0][1] * t.y + inv.m[0][2] * t.z);
  inv.m[1][3] = -(inv.m[1][0] * t.x + inv.m[1][1] * t.y + inv.m[1][2] * t.z);
  inv.m[2][3] = -(inv.m[2][0] * t.x + inv.m[2][1] * t.y + inv.m[2][2] * t.z);
  return inv;
}

inline Quat quat_from_yaw(float yaw) {
  const float h = yaw * 0.5f;
  return {std::cos(h), 0.f, std::sin(h), 0.f};
}

inline bool ray_hits_sphere(Vec3 origin, Vec3 dir, Vec3 center, float radius, float* t_hit) {
  const Vec3 oc = origin - center;
  const float a = dot(dir, dir);
  if (a < 1e-12f) return false;
  const float b = 2.f * dot(oc, dir);
  const float c = dot(oc, oc) - radius * radius;
  const float disc = b * b - 4.f * a * c;
  if (disc < 0.f) return false;
  const float sqrt_d = std::sqrt(disc);
  float t = (-b - sqrt_d) / (2.f * a);
  if (t < 0.f) t = (-b + sqrt_d) / (2.f * a);
  if (t < 0.f) return false;
  if (t_hit) *t_hit = t;
  return true;
}

// Axis-aligned box in world space. Origin-inside counts as a hit at t = 0.
inline bool ray_hits_aabb(Vec3 origin, Vec3 dir, Vec3 center, Vec3 half, float* t_hit) {
  const Vec3 bmin = center - half;
  const Vec3 bmax = center + half;
  float tmin = 0.f;
  float tmax = 1e9f;
  const float o[3] = {origin.x, origin.y, origin.z};
  const float d[3] = {dir.x, dir.y, dir.z};
  const float lo[3] = {bmin.x, bmin.y, bmin.z};
  const float hi[3] = {bmax.x, bmax.y, bmax.z};
  for (int i = 0; i < 3; ++i) {
    if (std::fabs(d[i]) < 1e-8f) {
      if (o[i] < lo[i] || o[i] > hi[i]) return false;
      continue;
    }
    const float inv = 1.f / d[i];
    float t1 = (lo[i] - o[i]) * inv;
    float t2 = (hi[i] - o[i]) * inv;
    if (t1 > t2) {
      const float tmp = t1;
      t1 = t2;
      t2 = tmp;
    }
    if (t1 > tmin) tmin = t1;
    if (t2 < tmax) tmax = t2;
    if (tmax < tmin) return false;
  }
  if (tmax < 0.f) return false;
  const float t = tmin >= 0.f ? tmin : 0.f;
  if (t_hit) *t_hit = t;
  return true;
}

// Oriented box: AABB in the model's local space (rotation applied).
inline bool ray_hits_obb(Vec3 origin, Vec3 dir, Vec3 center, Vec3 half, Quat rotation, float* t_hit) {
  const Quat inv = quat_conj(quat_normalize(rotation));
  const Vec3 local_o = quat_rotate(inv, origin - center);
  const Vec3 local_d = quat_rotate(inv, dir);
  return ray_hits_aabb(local_o, local_d, {0.f, 0.f, 0.f}, half, t_hit);
}

inline bool ray_hit_plane_y(Vec3 origin, Vec3 dir, float y, Vec3* hit) {
  if (std::fabs(dir.y) < 1e-6f) return false;
  const float t = (y - origin.y) / dir.y;
  if (t < 0.f) return false;
  if (hit) *hit = origin + dir * t;
  return true;
}

}  // namespace sf
