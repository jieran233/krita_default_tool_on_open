from krita import Krita

from .default_tool_on_open import DefaultToolOnOpenExtension

Krita.instance().addExtension(DefaultToolOnOpenExtension(Krita.instance()))
