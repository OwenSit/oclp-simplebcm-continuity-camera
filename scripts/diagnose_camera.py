#!/usr/bin/env python3
"""Read-only AVConference capability probe. Run on the actual Mac, outside a sandbox, with PyObjC."""
import ctypes
import objc
import Foundation  # Registers Foundation bridge

ctypes.CDLL("/System/Library/PrivateFrameworks/AVConference.framework/AVConference")
cls = objc.lookUpClass("VCHardwareSettingsMac")
o = cls.sharedInstance()
for name in ("isRemoteCameraSenderSupported", "canDoHEVC", "canDoHiDefEncoding",
             "isGVAEncoderAvailable", "supports1080pEncoding"):
    print(name, getattr(o, name)())
rules = objc.lookUpClass("VCVideoRuleCollectionsRemoteCameraMac")
print("Rule collection:", "PRESENT" if rules.sharedInstance() else "NIL")
