#include "ApltParser.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace
{

void setError(char* error, size_t size, const char* message)
{
	if (error != NULL && size > 0)
	{
		snprintf(error, size, "%s", message);
	}
}

char* nextToken(char*& cursor)
{
	while (*cursor == ' ' || *cursor == '\t' || *cursor == '\r' || *cursor == '\n')
	{
		++cursor;
	}
	if (*cursor == '\0')
	{
		return NULL;
	}

	char* token = cursor;
	while (*cursor != '\0' && *cursor != ' ' && *cursor != '\t' &&
		*cursor != '\r' && *cursor != '\n')
	{
		++cursor;
	}
	if (*cursor != '\0')
	{
		*cursor++ = '\0';
	}
	return token;
}

bool parseNumber(const char* token, double& value)
{
	if (token == NULL || *token == '\0')
	{
		return false;
	}

	char* end = NULL;
	value = strtod(token, &end);
	return end != token && *end == '\0' && std::isfinite(value);
}

}

namespace aplt
{

bool parseInstruction(const char* line, Instruction& instruction, char* error, size_t errorSize)
{
	char buffer[160];
	if (line == NULL || strlen(line) >= sizeof(buffer))
	{
		setError(error, errorSize, "instruction is too long");
		return false;
	}
	snprintf(buffer, sizeof(buffer), "%s", line);

	char* cursor = buffer;
	char* opcode = nextToken(cursor);
	char* first = nextToken(cursor);
	char* second = nextToken(cursor);
	char* extra = nextToken(cursor);

	Instruction parsed = {};
	if (opcode == NULL)
	{
		setError(error, errorSize, "empty instruction");
		return false;
	}

	if (strcmp(opcode, "version") == 0)
	{
		parsed.opcode = Opcode::Version;
		if (!parseNumber(first, parsed.first) || second != NULL)
		{
			setError(error, errorSize, "version requires one number");
			return false;
		}
	}
	else if (strcmp(opcode, "dimensions") == 0 || strcmp(opcode, "origin") == 0 ||
		strcmp(opcode, "goto") == 0 || strcmp(opcode, "draw") == 0)
	{
		if (first == NULL || second == NULL || extra != NULL ||
			!parseNumber(first, parsed.first) || !parseNumber(second, parsed.second))
		{
			setError(error, errorSize, "instruction requires two finite numbers");
			return false;
		}
		if (strcmp(opcode, "dimensions") == 0)
		{
			parsed.opcode = Opcode::Dimensions;
		}
		else if (strcmp(opcode, "origin") == 0)
		{
			parsed.opcode = Opcode::Origin;
		}
		else if (strcmp(opcode, "goto") == 0)
		{
			parsed.opcode = Opcode::Goto;
		}
		else
		{
			parsed.opcode = Opcode::Draw;
		}
	}
	else if (strcmp(opcode, "penswap") == 0)
	{
		if (first == NULL || second != NULL || strlen(first) >= sizeof(parsed.label))
		{
			setError(error, errorSize, "penswap requires one short label");
			return false;
		}
		parsed.opcode = Opcode::PenSwap;
		snprintf(parsed.label, sizeof(parsed.label), "%s", first);
	}
	else if (strcmp(opcode, "penup") == 0 || strcmp(opcode, "done") == 0)
	{
		if (first != NULL)
		{
			setError(error, errorSize, "instruction takes no parameters");
			return false;
		}
		parsed.opcode = strcmp(opcode, "penup") == 0 ? Opcode::PenUp : Opcode::Done;
	}
	else
	{
		setError(error, errorSize, "unknown instruction");
		return false;
	}

	instruction = parsed;
	return true;
}

}
