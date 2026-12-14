cmake_minimum_required(VERSION 3.15)
project(DeviceBroker LANGUAGES CXX)

if(NOT CMAKE_SYSTEM_NAME MATCHES "^(Darwin|Linux)$")
  message(FATAL_ERROR "DeviceBroker supports macOS and Linux.")
endif()

find_package(SQLite3 REQUIRED)
add_executable(borrow src/main.cpp src/broker.cpp src/owner.cpp src/check.cpp)
target_compile_features(borrow PRIVATE cxx_std_17)
if(TARGET SQLite3::SQLite3)
  target_link_libraries(borrow PRIVATE SQLite3::SQLite3)
else()
  target_link_libraries(borrow PRIVATE SQLite::SQLite3)
endif()

install(TARGETS borrow RUNTIME DESTINATION devicebroker)
install(FILES packaging/devicebroker.py DESTINATION devicebroker RENAME cli.py)
install(FILES cpu_lender.py DESTINATION devicebroker)
install(DIRECTORY console examples DESTINATION devicebroker
        FILES_MATCHING PATTERN "*.py" PATTERN "*.html" PATTERN "*.css"
        PATTERN "*.js" PATTERN "*.conf" PATTERN "__pycache__" EXCLUDE)
