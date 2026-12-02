
#slicer_add_python_unittest(SCRIPT ${MODULE_NAME}ModuleTest.py)

#-----------------------------------------------------------------------------
# test_flexreg_engine.py checks where the panel gets the FlexReg code it runs in
# Slicer: the pinned SADT-VISOR release, what is taken out of its archive and
# what is refused. Plain Python, so a Python3 ctest rather than a Slicer launch.
find_package(Python3 COMPONENTS Interpreter REQUIRED)

add_test(
  NAME FlexReg_test_flexreg_engine
  COMMAND ${Python3_EXECUTABLE} -m unittest test_flexreg_engine
  WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
  )
