"""A small OpenGL layer for the 3D scenes: an off-screen context and thin wrappers around ctypes and numpy.

No window ever opens. Linux uses EGL (works on a server without a screen, with a GPU or with Mesa's software
renderer), Windows uses WGL and macOS uses CGL. Everything needs OpenGL 4.1 core, which covers practically every
computer since about 2012. Set the environment variable CMS_GL=software on Linux to render without the GPU.
"""
import ctypes as C
import os
import sys

import numpy as np

_CTYPE = {"v": None, "i": C.c_int, "u": C.c_uint, "f": C.c_float, "p": C.c_void_p, "s": C.c_ssize_t}

# name: "return type:argument types"
_FUNCTIONS = {
    "ActiveTexture": "v:u", "AttachShader": "v:uu", "BindBuffer": "v:uu", "BindFramebuffer": "v:uu",
    "BindRenderbuffer": "v:uu", "BindTexture": "v:uu", "BindVertexArray": "v:u", "BlendFuncSeparate": "v:uuuu",
    "BlitFramebuffer": "v:iiiiiiiiuu", "BufferData": "v:uspu", "CheckFramebufferStatus": "u:u", "Clear": "v:u",
    "ClearColor": "v:ffff", "CompileShader": "v:u", "CreateProgram": "u:", "CreateShader": "u:u", "CullFace": "v:u",
    "DepthMask": "v:u", "Disable": "v:u", "DrawArrays": "v:uii", "DrawArraysInstanced": "v:uiii", "DrawBuffer": "v:u",
    "DrawElements": "v:uiup", "Enable": "v:u", "EnableVertexAttribArray": "v:u", "FramebufferRenderbuffer": "v:uuuu",
    "FramebufferTexture2D": "v:uuuui", "FrontFace": "v:u", "GenBuffers": "v:ip", "GenFramebuffers": "v:ip",
    "GenRenderbuffers": "v:ip", "GenTextures": "v:ip", "GenVertexArrays": "v:ip", "GenerateMipmap": "v:u",
    "GetError": "u:", "GetIntegerv": "v:up", "GetProgramInfoLog": "v:uipp", "GetProgramiv": "v:uup",
    "GetShaderInfoLog": "v:uipp", "GetShaderiv": "v:uup", "GetString": "p:u", "GetUniformLocation": "i:up",
    "LinkProgram": "v:u", "PixelStorei": "v:ui", "PolygonOffset": "v:ff", "ReadBuffer": "v:u",
    "ReadPixels": "v:iiiiuup", "RenderbufferStorageMultisample": "v:uiuii", "ShaderSource": "v:uipp",
    "TexImage2D": "v:uiiiiiuup", "TexImage3D": "v:uiiiiiiuup", "TexParameteri": "v:uui",
    "TexSubImage2D": "v:uiiiiiuup", "TexSubImage3D": "v:uiiiiiiiuup", "Uniform1f": "v:if", "Uniform1i": "v:ii",
    "Uniform2f": "v:iff", "Uniform3f": "v:ifff", "Uniform4f": "v:iffff", "UniformMatrix4fv": "v:iiup",
    "UseProgram": "v:u", "VertexAttribDivisor": "v:uu", "VertexAttribPointer": "v:uiuuip", "Viewport": "v:iiii",
}

# constants used in this package
ARRAY_BUFFER, ELEMENT_BUFFER, STATIC, DYNAMIC = 0x8892, 0x8893, 0x88E4, 0x88E8
TRIANGLES, STRIP = 4, 5
FRAMEBUFFER, READ_FB, DRAW_FB, RENDERBUFFER, COLOR0, DEPTH_ATT = 0x8D40, 0x8CA8, 0x8CA9, 0x8D41, 0x8CE0, 0x8D00
DEPTH_TEST, BLEND, CULL, OFFSET_FILL, MULTISAMPLE = 0x0B71, 0x0BE2, 0x0B44, 0x8037, 0x809D
FRONT, BACK, CW, COLOR_BIT, DEPTH_BIT = 0x0404, 0x0405, 0x0900, 0x4000, 0x100
TEX2D, TEX2D_ARRAY, REPEAT, CLAMP = 0x0DE1, 0x8C1A, 0x2901, 0x812F
FORMATS = {  # name: (internal format, format, type)
    "rgba8": (0x8058, 0x1908, 0x1401),
    "rgba16f": (0x881A, 0x1908, 0x1406),
    "rgba32f": (0x8814, 0x1908, 0x1406),
    "depth": (0x81A6, 0x1902, 0x1405),
}


# names of renderers that draw with the processor instead of a graphics card
SOFTWARE = ("llvmpipe", "softpipe", "swrast", "gdi generic", "microsoft basic render", "apple software")


class GLError(RuntimeError):
    """OpenGL is missing or too old. The message tells the user what to do."""


class _Functions:
    pass


gl = _Functions()
info = {}      # version, renderer and backend, filled by init()
_keep = []     # objects that must outlive the context


# ---------------------------------------------------------------- one context per platform
def _linux():
    try:
        egl = C.CDLL("libEGL.so.1")
    except OSError:
        raise GLError("3D scenes need EGL. On Ubuntu or Debian run: sudo apt-get install -y libegl1 libgl1 libgl1-mesa-dri")
    P, ip = C.c_void_p, C.POINTER(C.c_int)
    egl.eglGetProcAddress.restype, egl.eglGetProcAddress.argtypes = P, [C.c_char_p]
    egl.eglGetDisplay.restype, egl.eglGetDisplay.argtypes = P, [P]
    egl.eglInitialize.argtypes = [P, ip, ip]
    egl.eglChooseConfig.argtypes = [P, P, P, C.c_int, P]
    egl.eglCreateContext.restype, egl.eglCreateContext.argtypes = P, [P, P, P, P]
    egl.eglMakeCurrent.argtypes = [P, P, P, P]

    def ext(name, ret, *args):
        a = egl.eglGetProcAddress(name)
        return C.CFUNCTYPE(ret, *args)(a) if a else None

    displays, software = [], os.environ.get("CMS_GL", "").lower() == "software"
    query = ext(b"eglQueryDevicesEXT", C.c_uint, C.c_int, C.POINTER(P), ip)
    describe = ext(b"eglQueryDeviceStringEXT", C.c_char_p, P, C.c_int)
    platform = ext(b"eglGetPlatformDisplayEXT", P, C.c_uint, P, ip)
    if query and platform:
        devices, n = (P * 16)(), C.c_int()
        query(16, devices, C.byref(n))
        for i in range(n.value):
            features = (describe(devices[i], 0x3055) if describe else b"") or b""
            is_software = b"EGL_MESA_device_software" in features
            if is_software or not software:  # graphics cards first, the software renderer last
                displays.insert(len(displays) if is_software else i,
                                lambda d=devices[i]: platform(0x313F, d, None))  # EGL_PLATFORM_DEVICE
        displays.append(lambda: platform(0x31DD, None, None))  # surfaceless Mesa
    displays.append(lambda: egl.eglGetDisplay(None))
    for get in displays:
        dpy = get()
        a, b = C.c_int(), C.c_int()
        if not dpy or not egl.eglInitialize(dpy, C.byref(a), C.byref(b)):
            continue
        if not egl.eglBindAPI(0x30A2):  # desktop OpenGL
            continue
        cfg, n = P(), C.c_int()
        egl.eglChooseConfig(dpy, (C.c_int * 3)(0x3040, 8, 0x3038), C.byref(cfg), 1, C.byref(n))
        attribs = (C.c_int * 7)(0x3098, 4, 0x30FB, 1, 0x30FD, 1, 0x3038)  # 4.1 core profile
        ctx = egl.eglCreateContext(dpy, cfg if n.value else None, None, attribs)
        if ctx and egl.eglMakeCurrent(dpy, None, None, ctx):
            _keep.extend([egl, dpy, ctx])
            return "EGL", C.CFUNCTYPE, lambda name: egl.eglGetProcAddress(name.encode())
    raise GLError("no usable OpenGL 4.1 device found through EGL. Update the graphics driver, or install Mesa "
                  "(Ubuntu/Debian: sudo apt-get install -y libegl1 libgl1 libgl1-mesa-dri), which draws with the processor")


def _windows():
    P = C.c_void_p
    user32, gdi32, ogl = C.WinDLL("user32"), C.WinDLL("gdi32"), C.WinDLL("opengl32")

    class PixelFormat(C.Structure):
        _fields_ = [("nSize", C.c_ushort), ("nVersion", C.c_ushort), ("dwFlags", C.c_uint), ("iPixelType", C.c_ubyte),
                    ("cColorBits", C.c_ubyte), ("pad1", C.c_ubyte * 13), ("cDepthBits", C.c_ubyte),
                    ("cStencilBits", C.c_ubyte), ("pad2", C.c_ubyte * 3), ("masks", C.c_uint * 3)]

    user32.CreateWindowExW.restype = P
    user32.CreateWindowExW.argtypes = [C.c_uint, C.c_wchar_p, C.c_wchar_p, C.c_uint] + [C.c_int] * 4 + [P] * 4
    user32.GetDC.restype, user32.GetDC.argtypes = P, [P]
    gdi32.ChoosePixelFormat.argtypes = [P, P]
    gdi32.SetPixelFormat.argtypes = [P, C.c_int, P]
    for name, args in (("wglCreateContext", [P]), ("wglGetProcAddress", [C.c_char_p])):
        getattr(ogl, name).restype, getattr(ogl, name).argtypes = P, args
    ogl.wglMakeCurrent.argtypes = [P, P]
    ogl.wglDeleteContext.argtypes = [P]

    hwnd = user32.CreateWindowExW(0, "STATIC", "curio-map-studio", 0, 0, 0, 16, 16, None, None, None, None)
    hdc = user32.GetDC(hwnd)
    pf = PixelFormat(nSize=C.sizeof(PixelFormat), nVersion=1, dwFlags=0x24, cColorBits=32, cDepthBits=24)
    fmt = gdi32.ChoosePixelFormat(hdc, C.byref(pf))
    if not fmt or not gdi32.SetPixelFormat(hdc, fmt, C.byref(pf)):
        raise GLError("Windows returned no OpenGL pixel format. Install the graphics driver from the GPU vendor")
    old = ogl.wglCreateContext(hdc)
    if not old or not ogl.wglMakeCurrent(hdc, old):
        raise GLError("Windows could not create an OpenGL context. Install the graphics driver from the GPU vendor")

    def load(name):
        a = ogl.wglGetProcAddress(name.encode())
        if a in (None, 0, 1, 2, 3, C.c_void_p(-1).value):  # OpenGL 1.1 functions live in opengl32.dll itself
            f = getattr(ogl, name, None)
            a = C.cast(f, P).value if f else None
        return a

    create = load("wglCreateContextAttribsARB")
    if create:
        attribs = (C.c_int * 7)(0x2091, 4, 0x2092, 1, 0x9126, 1, 0)  # 4.1 core profile
        ctx = C.WINFUNCTYPE(P, P, P, P)(create)(hdc, None, C.cast(attribs, P))
        if ctx and ogl.wglMakeCurrent(hdc, ctx):
            ogl.wglDeleteContext(old)
            old = ctx
    _keep.extend([user32, gdi32, ogl, hwnd, hdc, old])
    return "WGL", C.WINFUNCTYPE, load


def _macos():
    P = C.c_void_p
    cgl = C.CDLL("/System/Library/Frameworks/OpenGL.framework/OpenGL")
    cgl.CGLChoosePixelFormat.argtypes = [P, P, P]
    cgl.CGLCreateContext.argtypes = [P, P, P]
    cgl.CGLSetCurrentContext.argtypes = [P]
    pix, n, ctx = P(), C.c_int(), P()
    for accelerated in ([73], []):  # kCGLPFAAccelerated first, then whatever the Mac offers
        attribs = (C.c_int * (6 + len(accelerated)))(99, 0x4100, 8, 24, *accelerated, 0)  # OpenGL 4 core profile
        if cgl.CGLChoosePixelFormat(attribs, C.byref(pix), C.byref(n)) == 0 and pix.value:
            break
    if not pix.value or cgl.CGLCreateContext(pix, None, C.byref(ctx)) or cgl.CGLSetCurrentContext(ctx):
        raise GLError("macOS could not create an OpenGL 4.1 context")
    _keep.extend([cgl, pix, ctx])

    def load(name):
        f = getattr(cgl, name, None)
        return C.cast(f, P).value if f else None
    return "CGL", C.CFUNCTYPE, load


def init():
    """Create the context once per process and load every function."""
    if info:
        return info
    backend, factory, load = {"win32": _windows, "darwin": _macos}.get(sys.platform, _linux)()
    for name, sig in _FUNCTIONS.items():
        ret, args = sig.split(":")
        address = load("gl" + name)
        if not address:
            raise GLError(f"this graphics driver has no gl{name}. 3D scenes need OpenGL 4.1; update the driver")
        setattr(gl, name, factory(_CTYPE[ret], *[_CTYPE[a] for a in args])(address))
    text = lambda k: (C.cast(gl.GetString(k), C.c_char_p).value or b"?").decode("utf-8", "replace")
    major, minor = C.c_int(), C.c_int()
    gl.GetIntegerv(0x821B, C.byref(major))
    gl.GetIntegerv(0x821C, C.byref(minor))
    if (major.value, minor.value) < (4, 1):
        raise GLError(f"3D scenes need OpenGL 4.1, this computer offers {text(0x1F02)}. Update the graphics driver")
    gl.PixelStorei(0x0CF5, 1)
    gl.PixelStorei(0x0D05, 1)
    renderer = text(0x1F01)
    info.update(backend=backend, version=text(0x1F02), renderer=renderer,
                software=any(x in renderer.lower() for x in SOFTWARE))
    return info


# ---------------------------------------------------------------- wrappers
def _gen(fn):
    x = C.c_uint()
    fn(1, C.byref(x))
    return x.value


def _ptr(a):
    return a.ctypes.data_as(C.c_void_p)


class Program:
    """A vertex + fragment shader. use(name=value, ...) sets uniforms by type."""

    def __init__(self, name, vertex, fragment, define=""):
        self.id = gl.CreateProgram()
        self.loc = {}
        for kind, src in ((0x8B31, vertex), (0x8B30, fragment)):
            sh = gl.CreateShader(kind)
            text = (C.c_char_p * 1)(("#version 410 core\n" + define + src).encode())
            gl.ShaderSource(sh, 1, C.cast(text, C.c_void_p), None)
            gl.CompileShader(sh)
            self._check(gl.GetShaderiv, gl.GetShaderInfoLog, sh, 0x8B81, name)
            gl.AttachShader(self.id, sh)
        gl.LinkProgram(self.id)
        self._check(gl.GetProgramiv, gl.GetProgramInfoLog, self.id, 0x8B82, name)

    @staticmethod
    def _check(get, log, obj, what, name):
        ok = C.c_int()
        get(obj, what, C.byref(ok))
        if not ok.value:
            buf = C.create_string_buffer(4000)
            log(obj, 4000, None, C.cast(buf, C.c_void_p))
            raise GLError(f"shader '{name}': {buf.value.decode('utf-8', 'replace')}")

    def use(self, **uniforms):
        gl.UseProgram(self.id)
        for k, v in uniforms.items():
            if k not in self.loc:
                self.loc[k] = gl.GetUniformLocation(self.id, C.cast(C.c_char_p(k.encode()), C.c_void_p))
            at = self.loc[k]
            if at < 0:
                continue
            if isinstance(v, (bool, int, np.integer)):
                gl.Uniform1i(at, int(v))
            elif isinstance(v, (float, np.floating)):
                gl.Uniform1f(at, float(v))
            else:
                a = np.ascontiguousarray(v, np.float32)
                if a.shape == (4, 4):
                    gl.UniformMatrix4fv(at, 1, 1, _ptr(a))
                else:
                    getattr(gl, f"Uniform{a.size}f")(at, *[float(x) for x in a.ravel()])
        return self


class Mesh:
    """Vertex arrays (n, k), an optional index array and optional per-instance arrays."""

    def __init__(self, arrays=(), index=None, instances=()):
        self.vao = _gen(gl.GenVertexArrays)
        gl.BindVertexArray(self.vao)
        self.count = len(arrays[0]) if len(arrays) else 4
        self.instances = len(instances[0]) if len(instances) else 0
        self.buffers = []
        for loc, (a, per_instance) in enumerate([(a, 0) for a in arrays] + [(a, 1) for a in instances]):
            a = np.ascontiguousarray(a, np.float32)
            a = a.reshape(len(a), -1)
            b = _gen(gl.GenBuffers)
            gl.BindBuffer(ARRAY_BUFFER, b)
            gl.BufferData(ARRAY_BUFFER, a.nbytes, _ptr(a), STATIC)
            gl.VertexAttribPointer(loc, a.shape[1], 0x1406, 0, 0, None)
            gl.EnableVertexAttribArray(loc)
            if per_instance:
                gl.VertexAttribDivisor(loc, 1)
            self.buffers.append(b)
        self.indices, self.elements = 0, None
        if index is not None:
            self.elements = _gen(gl.GenBuffers)
            self.reindex(index, STATIC)
        gl.BindVertexArray(0)

    def reindex(self, index, usage=DYNAMIC):
        """Replace the triangles."""
        index = np.ascontiguousarray(index, np.uint32)
        self.indices = index.size
        gl.BindVertexArray(self.vao)
        gl.BindBuffer(ELEMENT_BUFFER, self.elements)
        gl.BufferData(ELEMENT_BUFFER, index.nbytes, _ptr(index), usage)
        gl.BindVertexArray(0)

    def draw(self, mode=TRIANGLES, first=0, count=None):
        gl.BindVertexArray(self.vao)
        if self.instances:
            gl.DrawArraysInstanced(mode, 0, 4, self.instances)
        elif self.elements:
            if self.indices:
                gl.DrawElements(mode, self.indices if count is None else count, 0x1405, C.c_void_p(first * 4))
        else:
            gl.DrawArrays(mode, first, self.count if count is None else count)


class Texture:
    def __init__(self, w, h, fmt, data=None, layers=0, mipmap=False, linear=True, wrap=CLAMP, shadow=False):
        self.id = _gen(gl.GenTextures)
        self.w, self.h, self.fmt = w, h, fmt
        self.target = TEX2D_ARRAY if layers else TEX2D
        internal, f, kind = FORMATS[fmt]
        gl.BindTexture(self.target, self.id)
        if layers:
            gl.TexImage3D(self.target, 0, internal, w, h, layers, 0, f, kind, None)
            for i in range(layers):
                layer = np.ascontiguousarray(data[i])
                gl.TexSubImage3D(self.target, 0, 0, 0, i, w, h, 1, f, kind, _ptr(layer))
        else:
            data = None if data is None else np.ascontiguousarray(data)
            gl.TexImage2D(self.target, 0, internal, w, h, 0, f, kind, None if data is None else _ptr(data))
        if mipmap:
            gl.GenerateMipmap(self.target)
        low, high = (0x2703 if mipmap else 0x2601, 0x2601) if linear else (0x2600, 0x2600)
        for key, value in ((0x2801, low), (0x2800, high), (0x2802, wrap), (0x2803, CLAMP)):
            gl.TexParameteri(self.target, key, value)
        if shadow:  # compare on lookup, for the shadow map
            gl.TexParameteri(self.target, 0x884C, 0x884E)
            gl.TexParameteri(self.target, 0x884D, 0x0203)

    def update(self, data):
        _, f, kind = FORMATS[self.fmt]
        data = np.ascontiguousarray(data)
        gl.BindTexture(self.target, self.id)
        gl.TexSubImage2D(self.target, 0, 0, 0, self.w, self.h, f, kind, _ptr(data))

    def bind(self, unit):
        gl.ActiveTexture(0x84C0 + unit)
        gl.BindTexture(self.target, self.id)
        return unit


def framebuffer(color=None, depth=None):
    fb = _gen(gl.GenFramebuffers)
    gl.BindFramebuffer(FRAMEBUFFER, fb)
    if color:
        gl.FramebufferTexture2D(FRAMEBUFFER, COLOR0, TEX2D, color.id, 0)
    else:
        gl.DrawBuffer(0)
        gl.ReadBuffer(0)
    if depth:
        gl.FramebufferTexture2D(FRAMEBUFFER, DEPTH_ATT, TEX2D, depth.id, 0)
    complete("framebuffer")
    return fb


def multisampled(w, h, samples=4):
    """An HDR colour + depth target with anti-aliasing."""
    fb = _gen(gl.GenFramebuffers)
    gl.BindFramebuffer(FRAMEBUFFER, fb)
    limit = C.c_int()
    gl.GetIntegerv(0x8D57, C.byref(limit))
    for fmt, at in ((0x881A, COLOR0), (0x81A6, DEPTH_ATT)):
        rb = _gen(gl.GenRenderbuffers)
        gl.BindRenderbuffer(RENDERBUFFER, rb)
        gl.RenderbufferStorageMultisample(RENDERBUFFER, min(samples, max(1, limit.value)), fmt, w, h)
        gl.FramebufferRenderbuffer(FRAMEBUFFER, at, RENDERBUFFER, rb)
    complete("multisampled framebuffer")
    return fb


def complete(what):
    status = gl.CheckFramebufferStatus(FRAMEBUFFER)
    if status != 0x8CD5:
        raise GLError(f"{what} is not supported by this graphics driver (status {status:#x})")


def read_pixels(fb, w, h):
    out = np.empty((h, w, 4), np.uint8)
    gl.BindFramebuffer(FRAMEBUFFER, fb)
    gl.ReadPixels(0, 0, w, h, 0x1908, 0x1401, _ptr(out))
    return out


# ---------------------------------------------------------------- camera maths (row vectors in numpy, y down on screen)
def normalize(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def look_at(eye, target, up):
    f = normalize(np.subtract(target, eye))
    r = normalize(np.cross(f, up))
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3] = r, np.cross(r, f), -f
    m[:3, 3] = -m[:3, :3] @ np.asarray(eye, float)
    return m


def perspective(tan_half, aspect, near, far, shift_y=0.0):
    """tan_half = tan(half of the vertical field of view); shift_y moves the picture down (in half heights)."""
    m = np.zeros((4, 4))
    m[0, 0] = 1 / (tan_half * aspect)
    m[1, 1] = -1 / tan_half
    m[1, 2] = -shift_y
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = 2 * far * near / (near - far)
    m[3, 2] = -1
    return m


def orthographic(r, near, far):
    m = np.eye(4)
    m[0, 0] = m[1, 1] = 1 / r
    m[2, 2] = -2 / (far - near)
    m[2, 3] = -(far + near) / (far - near)
    return m
