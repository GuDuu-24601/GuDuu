# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fail-closed Linux worker confinement; call before reading untrusted media."""
import ctypes
import errno
import os
from pathlib import Path
import platform
import stat


def isolate(directory):
    if platform.system()!='Linux' or os.geteuid()==0:raise RuntimeError('CONVERTER_ISOLATION_UNAVAILABLE')
    libc=ctypes.CDLL(None,use_errno=True)
    def check(value):
        if value<0:raise RuntimeError('CONVERTER_ISOLATION_UNAVAILABLE')
        return value
    check(libc.prctl(38,1,0,0,0))  # PR_SET_NO_NEW_PRIVS, inherited across exec.
    # No pre-existing network descriptor may survive into a worker.
    for fd in (0,1,2):
        if stat.S_ISSOCK(os.fstat(fd).st_mode):raise RuntimeError('CONVERTER_ISOLATION_UNAVAILABLE')
    abi=check(libc.syscall(444,0,0,1))
    if abi<3:raise RuntimeError('CONVERTER_ISOLATION_UNAVAILABLE')
    class Ruleset(ctypes.Structure):_fields_=[('handled',ctypes.c_uint64)]
    class PathRule(ctypes.Structure):
        _pack_=1
        _fields_=[('allowed',ctypes.c_uint64),('parent',ctypes.c_int32)]
    # All supported filesystem rights, including cross-directory rename/truncate.
    rights=(1<<13)-1
    if abi>=2:rights|=1<<13
    if abi>=3:rights|=1<<14
    if abi>=5:rights|=1<<15
    rules=Ruleset(rights);fd=check(libc.syscall(444,ctypes.byref(rules),ctypes.sizeof(rules),0))
    try:
        readonly=(1<<0)|(1<<2)|(1<<3)
        paths=[('/usr',readonly),('/lib',readonly),('/lib64',readonly),('/etc/fonts',readonly),('/etc/ld.so.cache',1<<2),('/dev/urandom',1<<2),('/dev/null',(1<<1)|(1<<2)),(str(Path(__file__).resolve()),1<<2),(str(Path(__file__).with_name('privacy_image_worker.py').resolve()),1<<2),(str(Path(directory).resolve()),rights)]
        for name,allowed in paths:
            if not Path(name).exists():continue
            handle=os.open(name,os.O_PATH|os.O_CLOEXEC)
            try:
                if not stat.S_ISDIR(os.fstat(handle).st_mode):allowed&=(1<<0)|(1<<1)|(1<<2)|(1<<14)|(1<<15)
                rule=PathRule(allowed,handle);check(libc.syscall(445,fd,1,ctypes.byref(rule),0))
            finally:os.close(handle)
        check(libc.syscall(446,fd,0))
    finally:os.close(fd)
    deny_network()


def deny_network():
    """Apply the inherited network filter before parsing any input."""
    if platform.system() != 'Linux':
        raise RuntimeError('CONVERTER_ISOLATION_UNAVAILABLE')
    libc = ctypes.CDLL(None, use_errno=True)
    def check(value):
        if value < 0:
            raise RuntimeError('CONVERTER_ISOLATION_UNAVAILABLE')
    check(libc.prctl(38, 1, 0, 0, 0))
    for fd in (0, 1, 2):
        if stat.S_ISSOCK(os.fstat(fd).st_mode):
            raise RuntimeError('CONVERTER_ISOLATION_UNAVAILABLE')
    # Disallow network descriptors, io_uring networking, cross-process FD stealing
    # and ptrace. Unsupported ABIs fail closed; x32 syscalls cannot bypass x86 rules.
    machine=platform.machine()
    if machine=='aarch64':arch=0xc00000b7;denied=[198,199,117,270,271,425,426,427,438]
    elif machine=='x86_64':arch=0xc000003e;denied=[41,53,101,310,311,425,426,427,438]
    else:raise RuntimeError('CONVERTER_ISOLATION_UNAVAILABLE')
    class Filter(ctypes.Structure):_fields_=[('code',ctypes.c_ushort),('jt',ctypes.c_ubyte),('jf',ctypes.c_ubyte),('k',ctypes.c_uint)]
    class Program(ctypes.Structure):_fields_=[('length',ctypes.c_ushort),('filters',ctypes.POINTER(Filter))]
    instructions=[(0x20,0,0,4),(0x15,1,0,arch),(0x06,0,0,0x80000000),(0x20,0,0,0),(0x35,0,1,0x40000000),(0x06,0,0,0x80000000)]
    for number in denied:instructions.extend([(0x15,0,1,number),(0x06,0,0,0x00050000|errno.EPERM)])
    instructions.append((0x06,0,0,0x7fff0000));array=(Filter*len(instructions))(*(Filter(*x) for x in instructions));program=Program(len(array),array)
    check(libc.prctl(22,2,ctypes.byref(program),0,0))
