#include <stddef.h>
#include <stdio.h>

void selection_sort(int list[], size_t length) {
    for (size_t i = 0; i < length; ++i) {
        size_t smallest = i;
        for (size_t j = i + 1; j < length; ++j) {
            if (list[j] < list[smallest]) {
                smallest = j;
            }
        }
        int saved = list[i];
        list[i] = list[smallest];
        list[smallest] = saved;
    }
}

int main(void) {
    int list[] = {1, 6, 3, 2, 4, 5, 0};
    size_t length = sizeof list / sizeof list[0];
    selection_sort(list, length);
    for (size_t i = 0; i < length; ++i) {
        printf("%d%c", list[i], i + 1 == length ? '\n' : ' ');
    }
    return 0;
}
