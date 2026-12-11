#include "ApltParser.h"

#include <cassert>

int main()
{
	aplt::Instruction instruction;
	char error[80];

	assert(aplt::parseInstruction("draw 12.5 0", instruction, error, sizeof(error)));
	assert(instruction.opcode == aplt::Opcode::Draw);
	assert(instruction.first == 12.5);
	assert(instruction.second == 0.0);

	assert(aplt::parseInstruction("penswap dark_blue", instruction, error, sizeof(error)));
	assert(instruction.opcode == aplt::Opcode::PenSwap);
	assert(instruction.label[0] == 'd');

	assert(!aplt::parseInstruction("draw nan 0", instruction, error, sizeof(error)));
	assert(!aplt::parseInstruction("penup extra", instruction, error, sizeof(error)));
	assert(!aplt::parseInstruction("penswap label with-spaces", instruction, error, sizeof(error)));
}
