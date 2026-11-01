"""Record the audio one Windows process (and its children) plays. Windows 10 2004+ / Windows 11.

Uses ActivateAudioInterfaceAsync with VAD\\Process_Loopback, the API behind
Microsoft's ApplicationLoopback sample. The audio engine converts to 16 kHz
mono for us, so no resampling happens here.
"""
from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import POINTER, Structure, byref, c_int, c_longlong, c_uint32, c_uint64, c_ulong, c_ushort, c_void_p
from ctypes.wintypes import DWORD, HANDLE, LPCWSTR

import numpy as np

# comtypes initializes COM in the importing thread; the activation callback needs the multithreaded apartment.
if not hasattr(sys, "coinit_flags"):
    sys.coinit_flags = 0  # COINIT_MULTITHREADED
import comtypes  # noqa: E402
from comtypes import COMMETHOD, COMObject, GUID, HRESULT, IUnknown

VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0
VT_BLOB = 65
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
WAVE_FORMAT_PCM = 1


class WAVEFORMATEX(Structure):
    _fields_ = [("wFormatTag", c_ushort), ("nChannels", c_ushort), ("nSamplesPerSec", DWORD),
                ("nAvgBytesPerSec", DWORD), ("nBlockAlign", c_ushort), ("wBitsPerSample", c_ushort),
                ("cbSize", c_ushort)]


class BLOB(Structure):
    _fields_ = [("cbSize", c_ulong), ("pBlobData", c_void_p)]


class PROPVARIANT(Structure):
    _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort), ("blob", BLOB)]


class PROCESS_LOOPBACK_PARAMS(Structure):
    _fields_ = [("TargetProcessId", DWORD), ("ProcessLoopbackMode", c_int)]


class AUDIOCLIENT_ACTIVATION_PARAMS(Structure):
    _fields_ = [("ActivationType", c_int), ("ProcessLoopbackParams", PROCESS_LOOPBACK_PARAMS)]


class IAudioCaptureClient(IUnknown):
    _iid_ = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetBuffer",
                  (["out"], POINTER(c_void_p), "ppData"), (["out"], POINTER(c_uint32), "pNumFramesToRead"),
                  (["out"], POINTER(DWORD), "pdwFlags"), (["out"], POINTER(c_uint64), "pu64DevicePosition"),
                  (["out"], POINTER(c_uint64), "pu64QPCPosition")),
        COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "NumFramesRead")),
        COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(c_uint32), "pNumFramesInNextPacket")),
    ]


class IAudioClient(IUnknown):
    _iid_ = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
    _methods_ = [
        COMMETHOD([], HRESULT, "Initialize", (["in"], c_int, "ShareMode"), (["in"], DWORD, "StreamFlags"),
                  (["in"], c_longlong, "hnsBufferDuration"), (["in"], c_longlong, "hnsPeriodicity"),
                  (["in"], POINTER(WAVEFORMATEX), "pFormat"), (["in"], POINTER(GUID), "AudioSessionGuid")),
        COMMETHOD([], HRESULT, "GetBufferSize", (["out"], POINTER(c_uint32), "pNumBufferFrames")),
        COMMETHOD([], HRESULT, "GetStreamLatency", (["out"], POINTER(c_longlong), "phnsLatency")),
        COMMETHOD([], HRESULT, "GetCurrentPadding", (["out"], POINTER(c_uint32), "pNumPaddingFrames")),
        COMMETHOD([], HRESULT, "IsFormatSupported", (["in"], c_int, "ShareMode"),
                  (["in"], POINTER(WAVEFORMATEX), "pFormat"), (["out"], POINTER(POINTER(WAVEFORMATEX)), "ppClosest")),
        COMMETHOD([], HRESULT, "GetMixFormat", (["out"], POINTER(POINTER(WAVEFORMATEX)), "ppDeviceFormat")),
        COMMETHOD([], HRESULT, "GetDevicePeriod", (["out"], POINTER(c_longlong), "phnsDefault"),
                  (["out"], POINTER(c_longlong), "phnsMinimum")),
        COMMETHOD([], HRESULT, "Start"),
        COMMETHOD([], HRESULT, "Stop"),
        COMMETHOD([], HRESULT, "Reset"),
        COMMETHOD([], HRESULT, "SetEventHandle", (["in"], HANDLE, "eventHandle")),
        COMMETHOD([], HRESULT, "GetService", (["in"], POINTER(GUID), "riid"), (["out"], POINTER(POINTER(IUnknown)), "ppv")),
    ]


class IActivateAudioInterfaceAsyncOperation(IUnknown):
    _iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetActivateResult", (["out"], POINTER(HRESULT), "activateResult"),
                  (["out"], POINTER(POINTER(IUnknown)), "activatedInterface")),
    ]


class IActivateAudioInterfaceCompletionHandler(IUnknown):
    _iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
    _methods_ = [
        COMMETHOD([], HRESULT, "ActivateCompleted",
                  (["in"], POINTER(IActivateAudioInterfaceAsyncOperation), "activateOperation")),
    ]


class IAgileObject(IUnknown):
    _iid_ = GUID("{94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90}")
    _methods_ = []


class _Handler(COMObject):
    _com_interfaces_ = [IActivateAudioInterfaceCompletionHandler, IAgileObject]

    def __init__(self):
        super().__init__()
        self.done = threading.Event()
        self.client = None
        self.error = None

    def ActivateCompleted(self, operation):
        try:
            operation.AddRef()  # comtypes releases the wrapper later; keep the count balanced
            hr, unknown = operation.GetActivateResult()
            if hr < 0:
                self.error = f"activation failed (HRESULT 0x{hr & 0xFFFFFFFF:08X})"
            else:
                self.client = unknown.QueryInterface(IAudioClient)
        except Exception as exc:  # surfaces in the capture thread
            self.error = str(exc)
        finally:
            self.done.set()
        return 0


class ProcessLoopback:
    """Context manager. ``read()`` returns new float32 samples or None when nothing arrived."""

    def __init__(self, pid: int, rate: int = 16000, channels: int = 1):
        self.pid = pid
        self.rate = rate
        self.channels = channels
        self.client = None
        self.capture = None
        self._block = 2 * channels

    def __enter__(self):
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # this thread already has an apartment; activation still works with an agile handler
        params = AUDIOCLIENT_ACTIVATION_PARAMS(
            AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
            PROCESS_LOOPBACK_PARAMS(self.pid, PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE))
        prop = PROPVARIANT()
        prop.vt = VT_BLOB
        prop.blob.cbSize = ctypes.sizeof(params)
        prop.blob.pBlobData = ctypes.cast(byref(params), c_void_p)

        handler = _Handler()
        handler_ptr = handler.QueryInterface(IActivateAudioInterfaceCompletionHandler)
        operation = POINTER(IActivateAudioInterfaceAsyncOperation)()
        fn = ctypes.WinDLL("Mmdevapi.dll").ActivateAudioInterfaceAsync
        fn.argtypes = [LPCWSTR, POINTER(GUID), POINTER(PROPVARIANT), POINTER(IActivateAudioInterfaceCompletionHandler),
                       POINTER(POINTER(IActivateAudioInterfaceAsyncOperation))]
        fn.restype = HRESULT
        iid = IAudioClient._iid_
        fn(VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK, byref(iid), byref(prop), handler_ptr, byref(operation))
        if not handler.done.wait(timeout=5):
            raise RuntimeError("process loopback activation timed out")
        if handler.error or handler.client is None:
            raise RuntimeError(handler.error or "process loopback activation returned nothing")
        self.client = handler.client

        fmt = WAVEFORMATEX(WAVE_FORMAT_PCM, self.channels, self.rate, self.rate * self._block, self._block, 16, 0)
        flags = (AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM
                 | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY)
        self.client.Initialize(AUDCLNT_SHAREMODE_SHARED, flags, 2_000_000, 0, byref(fmt), None)
        self.capture = self.client.GetService(byref(IAudioCaptureClient._iid_)).QueryInterface(IAudioCaptureClient)
        self.client.Start()
        return self

    def read(self):
        chunks = []
        while True:
            size = self.capture.GetNextPacketSize()
            if not size:
                break
            data, frames, flags, _pos, _qpc = self.capture.GetBuffer()
            n = frames * self._block
            if flags & AUDCLNT_BUFFERFLAGS_SILENT or not data:
                chunks.append(np.zeros(frames * self.channels, dtype=np.float32))
            else:
                raw = ctypes.string_at(data, n)
                chunks.append(np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0)
            self.capture.ReleaseBuffer(frames)
        if not chunks:
            return None
        return np.concatenate(chunks)

    def __exit__(self, *exc):
        try:
            if self.client is not None:
                self.client.Stop()
        finally:
            self.capture = None
            self.client = None
        return False
