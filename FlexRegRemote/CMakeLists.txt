#-----------------------------------------------------------------------------
set(MODULE_NAME FlexRegRemote)

#-----------------------------------------------------------------------------

# The panel is the classic FlexReg one, generated from Automated Dental Tools'
# Visor/FlexRegVisor (see the header of FlexRegRemote.py). The patch, the curve
# and the registration run on this machine with the FlexReg tool's own code
# (FlexRegRemoteLib/engine.py downloads it from the pinned SADT-VISOR release):
# numpy and vtk, about a second, where a server would cost an upload of the
# scan and a download of the mesh per Update. Only the segmentation (Crown_Seg)
# and the mucogingival landmarks (ALI_IOS) go to the server.
# FlexRegRemoteLib, not FlexRegLib: both extensions can be installed together,
# and two packages of one name shadow each other.
set(FOLDER_LIBRARY FlexRegRemoteLib)

set(MODULE_PYTHON_RESOURCES
  Resources/Icons/${MODULE_NAME}.png
  Resources/UI/FlexReg.ui
  )

set(MODULE_PYTHON_SCRIPTS
  ${MODULE_NAME}.py
  FlexRegRemoteLib/__init__.py
  FlexRegRemoteLib/butterfly_preview.py
  FlexRegRemoteLib/engine.py
  FlexRegRemoteLib/labels.py
  FlexRegRemoteLib/mgl_patch.py
  FlexRegRemoteLib/orientation.py
  FlexRegRemoteLib/transform.py
  FlexRegRemoteLib/util.py
)

#-----------------------------------------------------------------------------
slicerMacroBuildScriptedModule(
  NAME ${MODULE_NAME}
  SCRIPTS ${MODULE_PYTHON_SCRIPTS}
  RESOURCES ${MODULE_PYTHON_RESOURCES}
  WITH_GENERIC_TESTS
  )

#-----------------------------------------------------------------------------
if(BUILD_TESTING)

  # Register the unittest subclass in the main script as a ctest.
  # Note that the test will also be available at runtime.
  slicer_add_python_unittest(SCRIPT ${MODULE_NAME}.py)

  # Additional build-time testing
  add_subdirectory(Testing)
endif()
