#include "worker.h"

int bump(int value) { return value + STEP; }
int run(int value) { return bump(value); }
