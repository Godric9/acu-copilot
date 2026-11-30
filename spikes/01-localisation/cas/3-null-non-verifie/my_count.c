#include <stddef.h>

int my_count_char(const char *s, char c)
{
    int count = 0;

    for (size_t i = 0; s[i] != '\0'; i++)
    {
        if (s[i] == c)
            count++;
    }
    return count;
}

int my_count_vowels(const char *s)
{
    const char *vowels = "aeiouy";
    int total = 0;

    if (s == NULL)
        return -1;
    for (size_t i = 0; vowels[i] != '\0'; i++)
        total += my_count_char(s, vowels[i]);
    return total;
}
