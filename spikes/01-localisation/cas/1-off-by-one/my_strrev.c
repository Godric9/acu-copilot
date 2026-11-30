#include <stddef.h>

size_t my_strlen(const char *s)
{
    size_t len = 0;

    while (s[len] != '\0')
        len++;
    return len;
}

char *my_strrev(char *s)
{
    size_t len = my_strlen(s);

    for (size_t i = 0; i < len / 2; i++)
    {
        size_t j = len - i;
        char tmp = s[i];

        s[i] = s[j];
        s[j] = tmp;
    }
    return s;
}
