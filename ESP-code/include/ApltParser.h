#pragma once

#include <stddef.h>

namespace aplt
{

enum class Opcode
{
	Version,
	Dimensions,
	Origin,
	Goto,
	Draw,
	PenUp,
	PenSwap,
	Done
};

struct Instruction
{
	Opcode opcode;
	double first;
	double second;
	char label[32];
};

bool parseInstruction(const char* line, Instruction& instruction, char* error, size_t errorSize);

}
