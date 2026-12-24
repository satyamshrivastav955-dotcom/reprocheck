#include <stdio.h>

int main(void) {
    /* __DATE__ and __TIME__ embed the compile time in the binary. */
    puts("built " __DATE__ " " __TIME__);
    return 0;
}
