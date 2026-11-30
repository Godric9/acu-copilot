#include <stddef.h>

size_t my_strlen(const char *s)
{
    size_t len = 0;

    while (s[len] != '\0')
        len++;
    return len;
}

char *my_strcpy(char *dest, const char *src)
{
    size_t i = 0;

    while (src[i] != '\0')
    {
        dest[i] = src[i];
        i++;
    }
    return dest;
}

char *my_strcat(char *dest, const char *src)
{
    my_strcpy(dest + my_strlen(dest), src);
    return dest;
}
